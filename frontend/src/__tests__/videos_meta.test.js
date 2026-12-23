// Videos online details (P2): TMDb's backdrop, rating, genres and credit on a film's and a show's
// page; the administrators' Online details view (household keys never shown again, switches, how
// fetching goes, each person's age limit); and "Find subtitles online" from a film's page. Made-up
// titles only; the API is faked.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const calls = [];
let answers = {};
const answer = (key) => {
  const found = answers[key];
  if (found instanceof Error) throw found;
  return typeof found === 'function' ? found() : found;
};
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => {
      calls.push(['GET', url]);
      return answer(url);
    },
    post: async (url, body) => {
      calls.push(['POST', url, body]);
      return answer(`POST ${url}`) ?? {};
    },
    put: async (url, body) => {
      calls.push(['PUT', url, body]);
      return answer(`PUT ${url}`) ?? {};
    },
  },
}));
const toasts = [];
vi.mock('../toast.js', () => ({
  showToast: (msg, kind) => toasts.push([kind, msg]),
  showDangerConfirm: (_title, _msg, ok) => ok(),
  showPromptToast: vi.fn(),
  showConfirmToast: vi.fn(),
}));

const meta = await import('../components/videos/videos-meta.js');
const detail = await import('../components/videos/videos-detail.js');
const showMod = await import('../components/videos/videos-show.js');
const online = await import('../components/videos/videos-online.js');
const subs = await import('../components/videos/videos-subs.js');
const homeMod = await import('../components/videos/videos-home.js');

const PATH = '/mnt/user/media/Films/Lantern Bay (2017)/Lantern Bay (2017).mkv';
const ITEM = {
  path: PATH,
  name: 'Lantern Bay (2017).mkv',
  kind: 'film',
  title: 'Lantern Bay',
  year: 2017,
  rating: 'PG-13',
  poster_url: '/api/videos/art?id=0123456789abcdef&kind=poster&v=1',
};
const DETAILS = {
  plot: 'A made-up plot about a lighthouse.',
  genres: ['Drama', 'Mystery'],
  backdrop_url: '/api/videos/art?id=0123456789abcdef&kind=backdrop&v=1',
  source: 'tmdb',
};
const PLAYS = { asleep: true, plays: null };

function onlineState(over = {}) {
  return {
    tmdb: { key_set: true, fetch: true, tvmaze: true, country: 'US', ...(over.tmdb || {}) },
    opensubtitles: { key_set: false, username: '', password_set: false, ...(over.opensubtitles || {}) },
    status: {
      running: false,
      last_run: Date.now() / 1000 - 120,
      error: '',
      titles: 12,
      matched: 10,
      not_found: 1,
      waiting: 1,
      cache_bytes: 2 * 1024 * 1024,
      cache_cap: 256 * 1024 * 1024,
      ...(over.status || {}),
    },
    countries: ['US', 'GB', 'DE', 'FR', 'ES'],
  };
}
const RATINGS = {
  people: [
    { username: 'admin', display_name: 'Admin', role: 'superadmin', limit: null },
    { username: 'robin', display_name: 'Robin', role: 'kid', limit: { country: 'DE', max_age: 12, unrated: false } },
  ],
  choices: {
    US: [
      { rating: 'G', age: 0 },
      { rating: 'PG-13', age: 13 },
    ],
    DE: [
      { rating: '6', age: 6 },
      { rating: '12', age: 12 },
    ],
  },
  details_on: true,
};

beforeEach(() => {
  calls.length = 0;
  toasts.length = 0;
  answers = {};
  document.body.innerHTML = '';
});
afterEach(() => vi.useRealTimers());

describe('what online details add to the pages', () => {
  it('the small parts: backdrop, the facts line with rating and genres, credit', () => {
    expect(meta.backdropHtml('')).toBe('');
    expect(String(meta.backdropHtml('/x.jpg'))).toContain('class="vapp-backdrop"');
    expect(meta.metaLineHtml([], null, [])).toBe('');
    const line = String(
      meta.metaLineHtml([2017, '', '1 h 52 min'], 'PG-13', ['Drama', 'Mystery', 'War', 'Family', 'Sport'])
    );
    expect(line).toContain('>PG-13<');
    expect(line).toContain('Drama · Mystery · War · Family');
    expect(line).not.toContain('Sport');
    const el = document.createElement('div');
    el.innerHTML = line;
    expect(el.textContent?.replace(/\s+/g, ' ').trim()).toBe(
      '2017 · 1 h 52 min · PG-13 · Drama · Mystery · War · Family'
    );
    expect(String(meta.metaLineHtml([], null, ['Drama']))).not.toContain('vapp-rating');
    expect(meta.creditHtml('')).toBe('');
    expect(String(meta.creditHtml('tmdb'))).toContain('not endorsed or certified by TMDB');
    expect(String(meta.creditHtml('tvmaze'))).toContain('TVmaze (CC BY-SA)');
  });

  it("a film's page shows the backdrop behind its header, poster, plot, rating, genres, credit and the subtitle entry", () => {
    const d = { item: ITEM, folder: '/mnt/user/media/Films', details: DETAILS, subtitles_online: true, lists: [] };
    const el = document.createElement('div');
    el.innerHTML = String(detail.detailHtml(d, null, PLAYS, []));
    // the backdrop is inside the header (behind it), not a band above it
    expect(el.querySelector('.vapp-head.has-art > .vapp-backdrop .vapp-backdrop-img')?.getAttribute('src')).toBe(
      DETAILS.backdrop_url
    );
    expect(el.querySelector('.vapp-poster img')?.getAttribute('src')).toBe(ITEM.poster_url);
    expect(el.querySelector('.vapp-plot')?.textContent).toBe(DETAILS.plot);
    expect(el.querySelector('.vapp-rating')?.textContent).toBe('PG-13');
    expect(el.querySelector('.vapp-genres')?.textContent).toBe('Drama · Mystery');
    expect(el.querySelector('.vapp-credit')).not.toBeNull();
    expect(detail.detailEntries(d, []).map((e) => e.act)).toContain('subs');
    el.innerHTML = String(detail.detailHtml({ ...d, details: {}, subtitles_online: false }, null, PLAYS, []));
    expect(el.querySelector('.vapp-backdrop')).toBeNull();
    expect(el.querySelector('.vapp-head.has-art')).toBeNull();
    expect(el.querySelector('.vapp-credit')).toBeNull();
    expect(detail.detailEntries({ ...d, subtitles_online: false }, []).map((e) => e.act)).not.toContain('subs');
  });

  it("a show's page shows TMDb's plot, rating and genres", () => {
    const show = {
      key: 'harbourlights',
      name: 'Harbour Lights',
      year: 2019,
      poster_url: null,
      backdrop_url: null,
      plot: 'A made-up show.',
      genres: ['Drama'],
      rating: 'TV-PG',
      source: 'tmdb',
      seasons: [{ season: 1, episodes: [] }],
      next: null,
    };
    const el = document.createElement('div');
    el.innerHTML = String(showMod.showHtml(show, 1));
    expect(el.querySelector('.vapp-plot')?.textContent).toBe('A made-up show.');
    expect(el.querySelector('.vapp-rating')?.textContent).toBe('TV-PG');
    expect(el.querySelector('.vapp-credit')).not.toBeNull();
    el.innerHTML = String(showMod.showHtml({ ...show, plot: '', rating: null, genres: [], source: '' }, 1));
    expect(el.querySelector('.vapp-plot')).toBeNull();
    expect(el.querySelector('.vapp-credit')).toBeNull();
  });
});

// the household cards as Video settings put them in its sections
const onlineHtml = (d) =>
  [
    d.online && online.tmdbHtml(d.online),
    d.online && online.subsHtml(d.online),
    d.ratings && online.limitsHtml(d.ratings),
  ]
    .filter(Boolean)
    .map(String)
    .join('');

describe('Online details for administrators', () => {
  const mount = (d) => {
    const body = document.createElement('div');
    body.innerHTML = String(onlineHtml(d));
    document.body.append(body);
    const reload = vi.fn();
    const bound = online.bindOnline({ body, reload });
    return { body, reload, bound };
  };

  it('loads only the parts the person may set', async () => {
    const state = onlineState(); // one copy: its last_run comes from the clock, a second call can differ by a millisecond
    answers['/api/videos/online'] = state;
    answers['/api/videos/ratings'] = new Error('403');
    expect(await online.loadOnline((u) => answer(u), { online: true, limits: true })).toEqual({
      online: state,
      ratings: null,
    });
    const none = await online.loadOnline(
      async (u) => {
        throw new Error(u);
      },
      { online: false, limits: false }
    );
    expect(none).toEqual({ online: null, ratings: null });
    expect(onlineHtml(none)).toBe('');
  });

  it('says how fetching goes', () => {
    expect(online.statusText(null)).toBe('');
    const text = online.statusText(onlineState().status);
    expect(text).toContain('Films and shows found: 10 of 12.');
    expect(text).toContain('Still to fetch: 1.');
    expect(text).toContain('Last fetched');
    expect(text).toContain('Pictures: 2 MB of 256 MB.');
    expect(online.statusText({ ...onlineState().status, running: true, error: 'key_refused' })).toMatch(
      /^TMDb refused the key\. .*Fetching now…/
    );
    for (const error of ['rate_limited', 'unreachable', 'failed'])
      expect(online.statusText({ ...onlineState().status, error })).toContain('later');
  });

  it('a set key is never shown: only "set" and Remove, and removing asks first', async () => {
    const { body, reload } = mount({ online: onlineState(), ratings: null });
    expect(body.querySelector('[data-vonl="tmdb:key"]')).toBeNull();
    expect(body.querySelector('.vset-box.is-row')?.textContent?.replace(/\s+/g, ' ').trim()).toBe(
      'TMDb API keyset Remove'
    );
    expect(String(online.onlineHtml(onlineState()))).toContain('data-vonl-remove="tmdb:key"');
    expect(body.querySelector('[data-vonl-status]')?.textContent).toContain('10 of 12');
    /** @type {HTMLElement} */ (body.querySelector('[data-vonl-remove="tmdb:key"]')).click();
    await vi.waitFor(() => expect(reload).toHaveBeenCalled());
    expect(calls).toContainEqual(['PUT', '/api/videos/online', { tmdb: { key: '' } }]);
    expect(toasts).toContainEqual(['success', 'Removed.']);
  });

  it('saving sends only what was typed; switches, country and Fetch now go at once', async () => {
    const st = onlineState({ tmdb: { key_set: false, tvmaze: false } });
    const { body } = mount({ online: st, ratings: null });
    expect(body.querySelector('[data-vonl-switch="tmdb:fetch"]')).toBeNull();
    expect(body.querySelector('[data-vonl-switch="tmdb:tvmaze"]')).not.toBeNull();
    /** @type {HTMLElement} */ (body.querySelector('[data-vonl-save="tmdb"]')).click();
    expect(toasts).toContainEqual(['error', 'Type it in first.']);
    const input = /** @type {HTMLInputElement} */ (body.querySelector('[data-vonl="tmdb:key"]'));
    expect(input.type).toBe('password');
    input.value = '  made-up-key  ';
    /** @type {HTMLElement} */ (body.querySelector('[data-vonl-save="tmdb"]')).click();
    await vi.waitFor(() => expect(calls.length).toBe(1));
    expect(calls[0]).toEqual(['PUT', '/api/videos/online', { tmdb: { key: 'made-up-key' } }]);

    document.body.innerHTML = '';
    calls.length = 0;
    const set = mount({ online: onlineState(), ratings: null }).body;
    const fetch = /** @type {HTMLInputElement} */ (set.querySelector('[data-vonl-switch="tmdb:fetch"]'));
    fetch.checked = false;
    fetch.dispatchEvent(new Event('change', { bubbles: true }));
    const country = /** @type {HTMLSelectElement} */ (set.querySelector('[data-vonl-country]'));
    country.value = 'DE';
    country.dispatchEvent(new Event('change', { bubbles: true }));
    /** @type {HTMLElement} */ (set.querySelector('[data-vonl-fetch]')).click();
    await vi.waitFor(() => expect(calls.length).toBe(3));
    expect(calls).toContainEqual(['PUT', '/api/videos/online', { tmdb: { fetch: false } }]);
    expect(calls).toContainEqual(['PUT', '/api/videos/online', { tmdb: { country: 'DE' } }]);
    expect(calls).toContainEqual(['POST', '/api/videos/online/fetch', {}]);
  });

  it("the household's OpenSubtitles account: key first, then user name and password", async () => {
    const before = mount({ online: onlineState(), ratings: null }).body;
    expect(before.querySelector('[data-vonl="opensubtitles:username"]')).toBeNull();
    /** @type {HTMLInputElement} */ (before.querySelector('[data-vonl="opensubtitles:key"]')).value = 'os-made-up';
    /** @type {HTMLElement} */ (before.querySelector('[data-vonl-save="opensubtitles"]')).click();
    await vi.waitFor(() => expect(calls.length).toBe(1));
    expect(calls[0][2]).toEqual({ opensubtitles: { key: 'os-made-up' } });

    document.body.innerHTML = '';
    calls.length = 0;
    const st = onlineState({ opensubtitles: { key_set: true } });
    const body = mount({ online: st, ratings: null }).body;
    // a set account shows as one line; Change opens its fields (bindSettings shows them)
    expect(body.querySelector('[data-vset-toggle="vset-subs"]')?.textContent).toBe('Change');
    expect(body.textContent).toContain('OpenSubtitles · key set');
    expect(body.querySelector('#vset-subs')?.hasAttribute('hidden')).toBe(true);
    /** @type {HTMLInputElement} */ (body.querySelector('[data-vonl="opensubtitles:username"]')).value = ' house ';
    /** @type {HTMLInputElement} */ (body.querySelector('[data-vonl="opensubtitles:password"]')).value = ' pw ';
    expect(online.typed(body, 'opensubtitles')).toEqual({ username: 'house', password: ' pw ' });
    const done = onlineState({ opensubtitles: { key_set: true, username: 'house', password_set: true } });
    const full = String(onlineHtml({ online: done, ratings: null }));
    expect(full).toContain('OpenSubtitles · account house');
    expect(full).not.toContain('data-vonl-save="opensubtitles"');
  });

  it("each person's limit: no limit for most, a country's rating, and unrated videos", async () => {
    const { body } = mount({ online: null, ratings: RATINGS });
    expect(body.querySelector('[data-vonl-nokey]')).toBeNull();
    const adminSel = /** @type {HTMLSelectElement} */ (body.querySelector('[data-vonl-limit="admin"]'));
    const robinSel = /** @type {HTMLSelectElement} */ (body.querySelector('[data-vonl-limit="robin"]'));
    expect(adminSel.value).toBe('');
    expect(robinSel.value).toBe('DE:12');
    // only a person with a limit has "Allow videos without a rating", named for them
    expect(body.querySelector('[data-vonl-unrated="admin"]')).toBeNull();
    expect(body.querySelector('[data-vonl-unrated="robin"]')?.getAttribute('aria-label')).toBe(
      'Robin: allow videos without a rating'
    );
    expect(body.querySelector('.vset-av')?.textContent).toBe('A');
    expect(online.limitValue(null)).toBe('');
    robinSel.value = 'US:13';
    robinSel.dispatchEvent(new Event('change', { bubbles: true }));
    const box = /** @type {HTMLInputElement} */ (body.querySelector('[data-vonl-unrated="robin"]'));
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    adminSel.value = '';
    adminSel.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(calls.length).toBe(3));
    expect(calls[0]).toEqual(['PUT', '/api/videos/ratings/robin', { country: 'US', max_age: 13, unrated: false }]);
    expect(calls[1]).toEqual(['PUT', '/api/videos/ratings/robin', { country: 'US', max_age: 13, unrated: true }]);
    expect(calls[2]).toEqual(['PUT', '/api/videos/ratings/admin', { country: null, max_age: null, unrated: false }]);
    expect(toasts).toContainEqual(['success', 'Age limit saved.']);
    const nokey = String(onlineHtml({ online: null, ratings: { ...RATINGS, details_on: false } }));
    expect(nokey).toContain('data-vonl-nokey');
  });

  it('a failed save says why', async () => {
    answers['PUT /api/videos/online'] = new Error('Server said no');
    const { body, bound } = mount({ online: onlineState(), ratings: null });
    const tv = /** @type {HTMLInputElement} */ (body.querySelector('[data-vonl-switch="tmdb:tvmaze"]'));
    tv.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(toasts).toContainEqual(['error', 'Could not save: Server said no']));
    bound.destroy();
  });
});

describe('Find subtitles online', () => {
  it('searches, says when it went by name, keeps one and closes on Escape', async () => {
    const opener = document.createElement('button');
    document.body.append(opener);
    const root = document.createElement('div');
    document.body.append(root);
    answers['POST /api/videos/subtitles/search'] = {
      by_name: true,
      results: [
        { file_id: 7, name: 'lantern.en.srt', language: 'en', hash_match: true, downloads: 3, hearing_impaired: true },
      ],
    };
    answers['POST /api/videos/subtitles/download'] = { saved: 'Lantern Bay (2017).en.srt' };
    const dlg = subs.openSubs({ root, path: PATH, title: 'Lantern Bay', opener });
    const box = /** @type {HTMLElement} */ (root.querySelector('.vapp-dialog'));
    expect(box.getAttribute('role')).toBe('dialog');
    expect(box.textContent).toContain('Subtitles for Lantern Bay');
    expect(document.activeElement?.matches('[data-vsubs-lang]')).toBe(true);
    /** @type {HTMLElement} */ (box.querySelector('[data-vsubs-search]')).click();
    await vi.waitFor(() => expect(box.querySelector('[data-vsubs-get="7"]')).not.toBeNull());
    expect(calls[0]).toEqual(['POST', '/api/videos/subtitles/search', { path: PATH, language: 'en' }]);
    expect(box.textContent).toContain('the search went by the name only');
    expect(box.textContent).toContain('Made for this file');
    expect(box.textContent).toContain('Downloads: 3');
    /** @type {HTMLElement} */ (box.querySelector('[data-vsubs-get="7"]')).click();
    await vi.waitFor(() => expect(box.textContent).toContain('Kept as Lantern Bay (2017).en.srt'));
    expect(calls[1]).toEqual(['POST', '/api/videos/subtitles/download', { path: PATH, file_id: 7, language: 'en' }]);
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(root.querySelector('.vapp-dialog')).toBeNull();
    expect(document.activeElement).toBe(opener);
    expect(typeof dlg.close).toBe('function');
  });

  it('says when nothing was found, when it was found by the file, and when a step failed', async () => {
    const root = document.createElement('div');
    document.body.append(root);
    answers['POST /api/videos/subtitles/search'] = { by_name: false, results: [] };
    subs.openSubs({ root, path: PATH, title: 'Lantern Bay' });
    const box = /** @type {HTMLElement} */ (root.querySelector('.vapp-dialog'));
    /** @type {HTMLElement} */ (box.querySelector('[data-vsubs-search]')).click();
    await vi.waitFor(() => expect(box.textContent).toContain('No subtitles found in this language.'));
    answers['POST /api/videos/subtitles/search'] = { by_name: false, results: [{ file_id: 8, language: 'de' }] };
    /** @type {HTMLElement} */ (box.querySelector('[data-vsubs-search]')).click();
    await vi.waitFor(() => expect(box.textContent).toContain('Subtitles found: 1'));
    answers['POST /api/videos/subtitles/download'] = new Error('Too many today');
    /** @type {HTMLElement} */ (box.querySelector('[data-vsubs-get="8"]')).click();
    await vi.waitFor(() => expect(box.textContent).toContain('It could not be downloaded: Too many today'));
    answers['POST /api/videos/subtitles/search'] = new Error('Offline');
    /** @type {HTMLElement} */ (box.querySelector('[data-vsubs-search]')).click();
    await vi.waitFor(() => expect(box.textContent).toContain('The search failed: Offline'));
    /** @type {HTMLElement} */ (box.querySelector('[data-vsubs-close]')).click();
    expect(root.querySelector('.vapp-dialog')).toBeNull();
  });
});

describe('in the Videos window', () => {
  function makeHost() {
    const root = document.createElement('div');
    root.innerHTML = `<button data-back hidden></button><h2></h2><input class="s"><button data-lib></button>
      <nav><button data-vapp-tab="home"></button></nav><div class="body"></div>`;
    document.body.append(root);
    return {
      root,
      body: /** @type {HTMLElement} */ (root.querySelector('.body')),
      heading: /** @type {HTMLElement} */ (root.querySelector('h2')),
      back: /** @type {HTMLElement} */ (root.querySelector('[data-back]')),
      search: /** @type {HTMLInputElement} */ (root.querySelector('.s')),
      tabs: /** @type {HTMLElement} */ (root.querySelector('nav')),
      settings: /** @type {HTMLElement} */ (root.querySelector('[data-lib]')),
      open: vi.fn(),
      files: vi.fn(),
      download: vi.fn(),
    };
  }
  const shown = (host) => vi.waitFor(() => expect(host.body.getAttribute('aria-busy')).toBe('false'));
  const LIB = {
    folders: [],
    excluded: [],
    reading: { active: false, files: 0, waiting: 0, folder: '' },
    why: '',
    can_manage: true,
  };

  it('a person with an age limit is told some videos are hidden', async () => {
    expect(homeMod.limitNote({ limited: false })).toBe('');
    const host = makeHost();
    const h = homeMod.createHome(host);
    answers['/api/videos/home'] = {
      up_next: [],
      new_films: [ITEM],
      lists: [],
      counts: { films: 1, shows: 0, home: 0 },
      indexed: true,
      why: '',
      limited: true,
    };
    answers['/api/videos/section?kind=films'] = { kind: 'films', items: [ITEM], limited: true };
    await h.home();
    await shown(host);
    expect(host.body.querySelector('[data-vapp-limited]')?.textContent).toContain('age limit');
    await h.section('films');
    await shown(host);
    expect(host.body.querySelector('[data-vapp-limited]')).not.toBeNull();
    h.destroy();
  });

  it('Video settings show age limits to whoever may set them, without the online keys', async () => {
    const host = makeHost();
    const h = homeMod.createHome(host);
    answers['/api/videos/library'] = { ...LIB, can_set_online: false, can_set_limits: true };
    answers['/api/videos/ratings'] = RATINGS;
    await h.settings();
    await shown(host);
    await vi.waitFor(() => expect(host.heading.textContent).toBe('Cinema settings'));
    await vi.waitFor(() => expect(host.body.querySelector('[data-vonl-limit="robin"]')).not.toBeNull());
    expect(host.body.querySelector('[data-vset-sec="online"],[data-vset-sec="sharing"]')).toBeNull();
    expect(calls.some((c) => c[1] === '/api/videos/online')).toBe(false); // not theirs to set
    expect(host.body.querySelector('[data-vonl-save="tmdb"]')).toBeNull();
    const sel = /** @type {HTMLSelectElement} */ (host.body.querySelector('[data-vonl-limit="robin"]'));
    sel.value = '';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(calls.filter((c) => c[1] === '/api/videos/ratings').length).toBe(2));
    h.destroy();
  });

  it("a film's page opens the subtitle search", async () => {
    const host = makeHost();
    const h = homeMod.createHome(host);
    answers['/api/videos/lists'] = { lists: [] };
    answers[`/api/videos/item?path=${encodeURIComponent(PATH)}`] = {
      item: ITEM,
      folder: '/mnt/user/media/Films',
      details: DETAILS,
      asleep: true,
      lists: [],
      subtitles_online: true,
    };
    await h.detail(PATH);
    await shown(host);
    expect(host.body.querySelector('.vapp-rating')?.textContent).toBe('PG-13');
    /** @type {HTMLElement} */ (host.body.querySelector('[data-vapp-detail-more]')).click();
    /** @type {HTMLElement} */ (host.root.querySelector('[data-vmenu="subs"]')).click();
    await vi.waitFor(() => expect(host.root.querySelector('.vapp-dialog')).not.toBeNull());
    expect(host.root.querySelector('.vapp-dialog')?.textContent).toContain('Subtitles for Lantern Bay');
    h.destroy();
  });
});
