// The Videos window's views (Videos P1): sections with sort, filter, years and A–Z; a show's page
// with seasons and watched ticks; marks and lists from the ⋯ menu; the detail page (tracks only while
// the drive is awake); Video settings for admins and others; the phone layout that never jumps; the
// player's settings kept with the account.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const calls = [];
let answers = {};
const answer = (url) => {
  const found = answers[url];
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
      return answers[`POST ${url}`] ?? {};
    },
    put: async (url, body) => {
      calls.push(['PUT', url, body]);
      return {};
    },
    patch: async (url, body) => {
      calls.push(['PATCH', url, body]);
      return {};
    },
    delete: async (url) => {
      calls.push(['DELETE', url]);
      return {};
    },
  },
}));
const toasts = [];
const actionToasts = [];
let promptAnswer = 'Weekend films';
vi.mock('../toast.js', () => ({
  showToast: (msg, kind) => toasts.push([kind, msg]),
  showActionToast: (msg, action, run) => actionToasts.push([msg, action, run]),
  showDangerConfirm: (_title, _msg, ok) => ok(),
  showPromptToast: (_title, _msg, _def, ok) => ok(promptAnswer),
  showConfirmToast: vi.fn(),
}));

const homeMod = await import('../components/videos/videos-home.js');
const sections = await import('../components/videos/videos-sections.js');
const showMod = await import('../components/videos/videos-show.js');
const actions = await import('../components/videos/videos-actions.js');
const detail = await import('../components/videos/videos-detail.js');
const library = await import('../components/videos/videos-library.js');
const settingsMod = await import('../components/videos/videos-settings.js');
const prefs = await import('../components/player/prefs.js');

const FILMS = '/mnt/user/media/Films';
const SHOW = '/mnt/user/media/TV/Harbour Lights';
const film = (title, over = {}) => ({
  path: `${FILMS}/${title}.mkv`,
  name: `${title}.mkv`,
  kind: 'film',
  title,
  year: 2000,
  seen: 1,
  progress: null,
  poster_url: null,
  ...over,
});
const ep = (season, episode, over = {}) => ({
  path: `${SHOW}/Season ${season}/Harbour Lights S0${season}E0${episode}.mkv`,
  name: `Harbour Lights S0${season}E0${episode}.mkv`,
  kind: 'episode',
  show: 'Harbour Lights',
  show_key: 'harbour lights',
  season,
  episode,
  title: '',
  ep_title: `Tide ${season}.${episode}`,
  progress: null,
  ...over,
});
const done = { position: 100, duration: 100, finished: true, updated: 5 };

function makeHost() {
  const root = document.createElement('div');
  root.innerHTML = `<button data-back hidden></button><h2></h2><input class="s"><button data-set></button>
    <nav><button data-vapp-tab="home"></button><button data-vapp-tab="films"></button><button data-vapp-tab="shows"></button><button data-vapp-tab="clips"></button><button data-vapp-tab="folders"></button></nav>
    <div class="body"></div>`;
  document.body.append(root);
  const host = {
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
  return host;
}
const shown = (host) => vi.waitFor(() => expect(host.body.getAttribute('aria-busy')).toBe('false'));
const click = (host, sel) => /** @type {HTMLElement} */ (host.body.querySelector(sel)).click();

let host;
let h;
beforeEach(() => {
  calls.length = 0;
  toasts.length = 0;
  actionToasts.length = 0;
  answers = {};
  promptAnswer = 'Weekend films';
  document.body.innerHTML = '';
  delete (/** @type {any} */ (globalThis).kibotoUser);
  host = makeHost();
  h = homeMod.createHome(host);
});
afterEach(() => {
  h.destroy();
  vi.useRealTimers();
  delete (/** @type {any} */ (window).openFolderBrowser);
});

describe('sections', () => {
  it('sort, the watched filter and years work on the loaded list', () => {
    const items = [
      film('Cobalt', { year: 1985, seen: 3 }),
      film('Amber', { year: 2012, seen: 1, progress: done }),
      film('Birch', { year: 1989, seen: 2, progress: { position: 40, duration: 100, updated: 9 } }),
    ];
    const names = (list) => list.map((i) => i.title);
    expect(names(sections.arrange(items, 'films', { sort: 'added', show: 'all' }))).toEqual([
      'Cobalt',
      'Birch',
      'Amber',
    ]);
    expect(names(sections.arrange(items, 'films', { sort: 'name', show: 'all' }))).toEqual([
      'Amber',
      'Birch',
      'Cobalt',
    ]);
    expect(names(sections.arrange(items, 'films', { sort: 'year', show: 'all' }))).toEqual([
      'Amber',
      'Birch',
      'Cobalt',
    ]);
    expect(names(sections.arrange(items, 'films', { sort: 'watched', show: 'all' }))).toEqual([
      'Birch',
      'Amber',
      'Cobalt',
    ]);
    expect(names(sections.arrange(items, 'films', { sort: 'name', show: 'watched' }))).toEqual(['Amber']);
    expect(names(sections.arrange(items, 'films', { sort: 'name', show: 'started' }))).toEqual(['Birch']);
    expect(names(sections.arrange(items, 'films', { sort: 'name', show: 'unwatched' }))).toEqual(['Cobalt']);
    expect(names(sections.arrange(items, 'films', { sort: 'name', show: 'all', decade: '1980' }))).toEqual([
      'Birch',
      'Cobalt',
    ]);
    const shows = [
      { key: 'a', name: 'Alder', count: 2, watched: 2, seen: 1 },
      { key: 'b', name: 'Beech', count: 2, watched: 1, seen: 2, last_watched: 4 },
      { key: 'c', name: 'Cedar', count: 2, watched: 0, seen: 3 },
    ];
    expect(sections.arrange(shows, 'shows', { sort: 'name', show: 'started' }).map((s) => s.key)).toEqual(['b']);
    expect(sections.arrange(shows, 'shows', { sort: 'watched', show: 'all' })[0].key).toBe('b');
    expect(
      sections.arrange([{ month: '2024-05' }, { month: '2023-01' }], 'home', { sort: 'name', show: 'all' })[0].month
    ).toBe('2024-05');
    expect(sections.letterOf('The Quiet Bay')).toBe('Q');
    expect(sections.letterOf('12 Rooms')).toBe('#');
    expect(sections.decadeOf(1999)).toBe(1990);
    expect(sections.decadeOf(null)).toBeNull();
    expect(sections.monthLabel('2024-05')).toContain('2024');
    expect(sections.monthLabel('')).toBe('No date');
  });

  it("the person's choice comes from and goes to their account", async () => {
    const user = { preferences: { videos: { sort: 'name', show: 'watched' } } };
    const plain = { density: 'comfortable', spoilers: false };
    expect(sections.savedView(user)).toEqual({ sort: 'name', show: 'watched', ...plain });
    expect(sections.savedView({ preferences: { videos: { sort: 'nope', density: 'huge' } } })).toEqual({
      sort: 'added',
      show: 'all',
      ...plain,
    });
    expect(sections.savedView(null)).toEqual({ sort: 'added', show: 'all', ...plain });
    expect(sections.savedView({ preferences: { videos: { density: 'compact', spoilers: true } } })).toMatchObject({
      density: 'compact',
      spoilers: true,
    });
    await sections.saveView({ sort: 'year', show: 'all', decade: '1990', genre: 'Drama' }, user);
    const sent = { sort: 'year', show: 'all', ...plain };
    expect(user.preferences.videos).toEqual(sent);
    expect(calls).toContainEqual(['PUT', '/api/auth/me/preferences', { videos: sent }]);
  });

  it('Films: sort, filter chips with arrow keys, years, and the A–Z jump scrolls the section only', async () => {
    const many = Array.from({ length: 40 }, (_, i) =>
      film(`${String.fromCharCode(65 + (i % 26))}title ${i}`, { year: 1990 + (i % 3) * 10, seen: i })
    );
    answers['/api/videos/section?kind=films'] = { kind: 'films', items: many };
    await h.section('films');
    await shown(host);
    expect(host.heading.textContent).toBe('Films');
    expect(host.tabs.querySelector('[data-vapp-tab="films"]')?.getAttribute('aria-current')).toBe('page');
    expect(host.tabs.querySelector('[data-focus-first]')?.getAttribute('data-vapp-tab')).toBe('films');
    expect(host.body.querySelectorAll('[data-vapp-detail]').length).toBe(40);
    expect(host.body.querySelector('.vapp-az')).toBeNull(); // only when sorted by name
    const sort = /** @type {HTMLSelectElement} */ (host.body.querySelector('[data-vapp-sort]'));
    sort.value = 'name';
    sort.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(calls).toContainEqual([
        'PUT',
        '/api/auth/me/preferences',
        { videos: { sort: 'name', show: 'all', density: 'comfortable', spoilers: false } },
      ])
    );
    expect(host.body.querySelector('.vapp-az')).toBeTruthy();
    expect(document.activeElement).toBe(host.body.querySelector('[data-vapp-sort]'));
    // the jump moves the section's own scroll, never the page (no scrollIntoView)
    const spy = vi.fn();
    Element.prototype.scrollIntoView = spy;
    click(host, '[data-vapp-letter="C"]');
    expect(spy).not.toHaveBeenCalled();
    expect(document.activeElement?.closest('[data-vapp-letter-of]')?.getAttribute('data-vapp-letter-of')).toBe('C');
    const pick = /** @type {HTMLSelectElement} */ (host.body.querySelector('[data-vapp-letter-pick]'));
    pick.value = 'D';
    pick.dispatchEvent(new Event('change', { bubbles: true }));
    expect(sections.jumpTo(host.body, '#')).toBe(false);
    // chips: a radio group moved with the arrow keys
    const chip = /** @type {HTMLElement} */ (host.body.querySelector('[data-vapp-filter="all"]'));
    chip.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(host.body.querySelector('[data-vapp-filter="unwatched"]')?.getAttribute('aria-checked')).toBe('true');
    click(host, '[data-vapp-filter="watched"]');
    expect(host.body.textContent).toContain('Nothing here matches');
    click(host, '[data-vapp-filter="all"]');
    // decades are in the Filter menu (no genres known here, so only years)
    click(host, '[data-vapp-filters]');
    expect(host.root.querySelector('.vapp-menu [data-vmenu="genre"]')).toBeNull();
    /** @type {HTMLElement} */ (host.root.querySelector('[data-vmenu="decade"][data-vmenu-arg="2010"]')).click();
    expect(host.body.querySelectorAll('[data-vapp-detail]').length).toBe(13);
    expect(host.body.querySelector('[data-vapp-filters]')?.textContent).toContain('Filter: 2010s');
    expect(host.body.querySelector('.vapp-total')?.textContent).toBe('Films: 13 of 40');
  });

  it('TV shows and Home videos by month; empty sections say how Kiboto sorts', async () => {
    answers['/api/videos/section?kind=shows'] = {
      kind: 'shows',
      shows: [{ key: 'harbour lights', name: 'Harbour Lights', count: 3, watched: 3 }],
    };
    await h.section('shows');
    await shown(host);
    expect(host.body.textContent).toContain('3 of 3 watched');
    expect(host.body.querySelector('[data-vapp-show="harbour lights"]')).toBeTruthy();
    answers['/api/videos/section?kind=home'] = {
      kind: 'home',
      items: [
        { path: '/p/VID_20240501.mp4', name: 'VID_20240501.mp4', kind: 'home', month: '2024-05' },
        { path: '/p/VID_20240502.mp4', name: 'VID_20240502.mp4', kind: 'home', month: '2024-05' },
        { path: '/p/clip.mp4', name: 'clip.mp4', kind: 'home', month: '' },
      ],
    };
    await h.section('clips');
    await shown(host);
    expect(host.body.querySelectorAll('.vapp-section').length).toBe(2);
    expect(host.body.textContent).toContain('No date');
    // a home video plays at once, with the others of the view for next and previous
    click(host, '[data-vapp-open="/p/VID_20240502.mp4"]');
    expect(host.open).toHaveBeenCalledWith(
      '/p/VID_20240502.mp4',
      'VID_20240502.mp4',
      expect.arrayContaining([{ path: '/p/clip.mp4', name: 'clip.mp4' }]),
      {}
    );
    answers['/api/videos/section?kind=films'] = { kind: 'films', items: [] };
    await h.section('films');
    await shown(host);
    expect(host.body.textContent).toContain('movie.nfo');
    expect(String(homeMod.sectionHtml('shows', [], { sort: 'added', show: 'all' }))).toContain('S01E02');
    expect(String(homeMod.sectionHtml('home', [], { sort: 'added', show: 'all' }))).toContain('by month');
  });
});

describe("a show's page", () => {
  const harbour = () => ({
    key: 'harbour lights',
    name: 'Harbour Lights',
    year: 2019,
    seasons: [
      {
        season: 1,
        episodes: [ep(1, 1, { progress: done }), ep(1, 2, { progress: { position: 600, duration: 1200 } })],
      },
      { season: 2, episodes: [ep(2, 1)] },
      { season: 0, episodes: [ep(0, 1)] },
    ],
    next: ep(1, 2),
    next_how: 'resume',
  });

  it('labels, the next episode and the seasons', () => {
    expect(showMod.seLabel({ season: 2, episode: 3 })).toBe('S2 E3');
    expect(showMod.seLabel({ season: 2 })).toBe('S2');
    expect(showMod.seLabel(null)).toBe('');
    expect(showMod.seasonName(0)).toBe('Specials');
    expect(showMod.nextLabel({ next: ep(1, 2), next_how: 'resume' })).toBe('Resume S1 E2');
    expect(showMod.nextLabel({ next: ep(1, 1), next_how: 'again' })).toBe('Play S1 E1 again');
    expect(showMod.nextLabel({ next: ep(2, 1), next_how: 'next' })).toBe('Play S2 E1');
    expect(showMod.nextLabel({})).toBe('');
    expect(showMod.firstSeason({ seasons: [{ season: 3 }] })).toBe(3);
    const one = String(
      showMod.showHtml(
        { name: 'Solo', seasons: [{ season: 1, episodes: [ep(1, 1, { episode: null, ep_title: '' })] }] },
        1
      )
    );
    expect(one).toContain('Season 1');
    expect(one).not.toContain('role="tablist"');
  });

  it('opens at the next episode’s season with ticks; seasons switch by click and arrow keys; a season is marked at once', async () => {
    answers['/api/videos/show?key=harbour%20lights'] = harbour;
    await h.show('harbour lights');
    await shown(host);
    expect(host.heading.textContent).toBe('Harbour Lights');
    expect(host.body.textContent).toContain('1 of 4 watched');
    expect(host.body.querySelector('.vapp-season[aria-selected="true"]')?.textContent).toBe('Season 1');
    expect(host.body.querySelectorAll('.vapp-ep.is-done .vapp-ep-state.is-done').length).toBe(1);
    expect(host.body.textContent).toContain('10 min left');
    expect(host.body.querySelector('.vapp-actions .is-primary')?.textContent?.trim()).toBe('Resume S1 E2');
    const tabs = [...host.body.querySelectorAll('.vapp-season')].map((b) => b.textContent);
    expect(tabs).toEqual(['Season 1', 'Season 2', 'Specials']);
    click(host, '[data-vapp-season="2"]');
    expect(host.body.textContent).toContain('Tide 2.1');
    expect(document.activeElement?.getAttribute('data-vapp-season')).toBe('2');
    document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(host.body.querySelector('.vapp-season[aria-selected="true"]')?.textContent).toBe('Specials');
    document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    click(host, '[data-vapp-show-more]');
    /** @type {HTMLElement} */ (host.root.querySelector('[data-vmenu="season-watched"]')).click();
    await vi.waitFor(() =>
      expect(calls).toContainEqual(['POST', '/api/videos/marks', { paths: [ep(2, 1).path], action: 'watched' }])
    );
    expect(toasts).toContainEqual(['success', 'Marked as watched.']);
    // an episode plays with the whole show for next and previous
    await shown(host);
    click(host, `[data-vapp-open="${ep(1, 2).path}"]`);
    const gallery = host.open.mock.calls.at(-1)[2];
    expect(gallery.map((g) => g.name)).toEqual([ep(1, 1).name, ep(1, 2).name, ep(2, 1).name, ep(0, 1).name]);
  });
});

describe("a show's page: Mark season as watched beside Resume (mediacv-a)", () => {
  it('the button marks the season shown at once, by path', async () => {
    answers['/api/videos/show?key=harbour%20lights'] = () => ({
      key: 'harbour lights',
      name: 'Harbour Lights',
      seasons: [{ season: 1, episodes: [ep(1, 1, { progress: done }), ep(1, 2)] }],
      next: ep(1, 2),
      next_how: 'next',
    });
    await h.show('harbour lights');
    await shown(host);
    const btn = /** @type {HTMLElement} */ (host.body.querySelector('[data-vapp-season-mark]'));
    expect(btn.textContent).toBe('Mark season as watched');
    btn.click();
    await vi.waitFor(() =>
      expect(calls).toContainEqual([
        'POST',
        '/api/videos/marks',
        { paths: [ep(1, 1).path, ep(1, 2).path], action: 'watched' },
      ])
    );
  });
});

describe('marks and lists from the ⋯ menu', () => {
  const homeData = () => ({
    up_next: [film('Amber', { position: 300, duration: 6000 })],
    new_films: [film('Birch')],
    lists: [
      { id: 'mine', name: '', family: false, count: 0, can_edit: true, items: [] },
      { id: 4, name: 'Friday nights', family: true, count: 1, can_edit: true, items: [film('Cobalt')] },
    ],
    can_make_lists: true,
    counts: { films: 3, shows: 0, home: 0 },
    indexed: true,
  });
  const allLists = () => ({
    lists: [
      { id: 'mine', name: '', family: false, can_edit: true, items: [film('Birch')] },
      { id: 4, name: 'Friday nights', family: true, can_edit: true, items: [film('Cobalt')] },
      { id: 5, name: 'Kids', family: true, can_edit: false, items: [] },
    ],
  });

  it('the entries follow where the card is and which lists hold it', () => {
    const lists = allLists().lists;
    const acts = (ctx) => actions.menuEntries(ctx).map((e) => `${e.act}${e.arg ? ':' + e.arg : ''}`);
    expect(acts({ item: film('Amber'), where: 'continue', lists, inLists: [] })).toEqual([
      'play',
      'details',
      'watched',
      'hide',
      'list-add:mine',
      'list-add:4',
      'files',
    ]);
    expect(acts({ item: film('Birch', { progress: done }), lists, inLists: ['mine'] })).toEqual([
      'play',
      'details',
      'unwatched',
      'list-remove:mine',
      'list-add:4',
      'files',
    ]);
    expect(acts({ item: film('Cobalt'), where: 'list', listId: 4, lists })).toContain('list-remove:4');
    expect(actions.listName({ family: false })).toBe('My list');
    expect(actions.listName({ family: true, name: 'Kids' })).toBe('Kids');
  });

  it('marks watched, takes a film off Up next (with Undo) and changes lists, by path only', async () => {
    answers['/api/videos/home'] = homeData;
    answers['/api/videos/lists'] = allLists;
    await h.home();
    await shown(host);
    expect(host.tabs.querySelector('[data-vapp-tab="shows"]')?.hasAttribute('hidden')).toBe(true);
    // Up next: the ⋯ button
    click(host, `[data-vapp-row="up"] [data-vapp-more]`);
    await vi.waitFor(() => expect(host.root.querySelector('.vapp-menu')).toBeTruthy());
    const menu = /** @type {HTMLElement} */ (host.root.querySelector('.vapp-menu'));
    expect(menu.textContent).toContain('Remove from Up next');
    expect(document.activeElement?.getAttribute('data-vmenu')).toBe('play');
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    expect(document.activeElement?.getAttribute('data-vmenu')).toBe('details');
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }));
    /** @type {HTMLElement} */ (menu.querySelector('[data-vmenu="hide"]')).click();
    await vi.waitFor(() =>
      expect(calls).toContainEqual(['POST', '/api/videos/marks', { paths: [film('Amber').path], action: 'hide' }])
    );
    expect(host.root.querySelector('.vapp-menu')).toBeNull();
    // Undo puts it back: the mark is taken off again, watched or not stays as it was
    await vi.waitFor(() => expect(actionToasts.length).toBe(1));
    expect(actionToasts[0][0]).toBe('Removed from Up next.');
    expect(actionToasts[0][1]).toBe('Undo');
    actionToasts[0][2]();
    await vi.waitFor(() =>
      expect(calls).toContainEqual(['POST', '/api/videos/marks', { paths: [film('Amber').path], action: 'unhide' }])
    );
    await vi.waitFor(() => expect(toasts).toContainEqual(['success', 'Back in Up next.']));
    // nothing opened the file: only the NAS's records were asked
    expect(calls.filter((c) => c[0] === 'GET').every((c) => c[1].startsWith('/api/videos/'))).toBe(true);

    // a right click on a card opens the same menu; Escape closes it
    await shown(host);
    const card = /** @type {HTMLElement} */ (host.body.querySelector(`[data-vapp-item="${film('Birch').path}"]`));
    card.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(host.root.querySelector('.vapp-menu')).toBeTruthy());
    expect(host.root.querySelector('.vapp-menu')?.textContent).toContain('Remove from My list');
    host.root
      .querySelector('.vapp-menu-sheet')
      ?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(host.root.querySelector('.vapp-menu')).toBeNull();
    // Shift+F10 on a card, then a family list
    card.dispatchEvent(new KeyboardEvent('keydown', { key: 'F10', shiftKey: true, bubbles: true }));
    await vi.waitFor(() => expect(host.root.querySelector('[data-vmenu="list-add"]')).toBeTruthy());
    /** @type {HTMLElement} */ (host.root.querySelector('[data-vmenu="list-add"][data-vmenu-arg="4"]')).click();
    await vi.waitFor(() =>
      expect(calls).toContainEqual([
        'POST',
        '/api/videos/lists/4/items',
        { paths: [film('Birch').path], action: 'add' },
      ])
    );
    expect(toasts).toContainEqual(['success', 'Added to Friday nights.']);
    // the menu's other entries: details, play, files, mark
    await shown(host);
    const run = async (act) => {
      click(host, `[data-vapp-item="${film('Birch').path}"] [data-vapp-more]`);
      await vi.waitFor(() => expect(host.root.querySelector(`[data-vmenu="${act}"]`)).toBeTruthy());
      /** @type {HTMLElement} */ (host.root.querySelector(`[data-vmenu="${act}"]`)).click();
    };
    await run('files');
    expect(host.files).toHaveBeenCalledWith(FILMS);
    await run('play');
    expect(host.open).toHaveBeenCalledWith(film('Birch').path, film('Birch').name, null, {});
    await run('watched');
    await vi.waitFor(() =>
      expect(calls).toContainEqual(['POST', '/api/videos/marks', { paths: [film('Birch').path], action: 'watched' }])
    );
  });

  it('a long press opens the menu on touch screens, and the click after it does nothing', () => {
    vi.useFakeTimers();
    const root = document.createElement('div');
    root.innerHTML = '<div data-vapp-item="/x.mkv"><button>card</button></div>';
    const pressed = vi.fn();
    const clicked = vi.fn();
    root.addEventListener('click', clicked);
    const off = actions.bindLongPress(root, pressed, 500);
    const btn = /** @type {HTMLElement} */ (root.querySelector('button'));
    btn.dispatchEvent(new Event('touchstart', { bubbles: true }));
    vi.advanceTimersByTime(499);
    btn.dispatchEvent(new Event('touchend', { bubbles: true }));
    expect(pressed).not.toHaveBeenCalled();
    btn.dispatchEvent(new Event('touchstart', { bubbles: true }));
    vi.advanceTimersByTime(500);
    expect(pressed).toHaveBeenCalledTimes(1);
    btn.click();
    expect(clicked).not.toHaveBeenCalled();
    btn.click();
    expect(clicked).toHaveBeenCalledTimes(1);
    off();
  });

  it('a family list: made by an adult, renamed, emptied of a film and deleted', async () => {
    answers['/api/videos/home'] = homeData;
    answers['/api/videos/lists'] = allLists;
    answers['POST /api/videos/lists'] = { id: 4, name: 'Weekend films', family: true };
    await h.home();
    await shown(host);
    click(host, '[data-vapp-new-list]');
    await vi.waitFor(() => expect(calls).toContainEqual(['POST', '/api/videos/lists', { name: 'Weekend films' }]));
    await vi.waitFor(() => expect(h.view).toBe('list'));
    await shown(host);
    expect(host.heading.textContent).toBe('Friday nights');
    expect(host.body.textContent).toContain('Everyone in the household sees this list');
    promptAnswer = 'Saturday';
    click(host, '[data-vapp-list-rename]');
    await vi.waitFor(() => expect(calls).toContainEqual(['PATCH', '/api/videos/lists/4', { name: 'Saturday' }]));
    await shown(host);
    click(host, '[data-vapp-more]');
    await vi.waitFor(() =>
      expect(host.root.querySelector('[data-vmenu="list-remove"][data-vmenu-arg="4"]')).toBeTruthy()
    );
    /** @type {HTMLElement} */ (host.root.querySelector('[data-vmenu="list-remove"][data-vmenu-arg="4"]')).click();
    await vi.waitFor(() =>
      expect(calls).toContainEqual([
        'POST',
        '/api/videos/lists/4/items',
        { paths: [film('Cobalt').path], action: 'remove' },
      ])
    );
    await shown(host);
    click(host, '[data-vapp-list-delete]');
    await vi.waitFor(() => expect(calls).toContainEqual(['DELETE', '/api/videos/lists/4']));
    await vi.waitFor(() => expect(h.view).toBe('home'));
    // My list from "See all"; a list that is gone says so; a refused change says why
    await shown(host);
    answers['/api/videos/lists'] = { lists: [] };
    await h.list('mine');
    expect(host.body.textContent).toContain('This list is gone');
    expect(
      String(
        homeMod.homeHtml({ lists: [{ id: 'mine', family: false, count: 1, can_edit: true, items: [film('Amber')] }] })
      )
    ).toContain('data-vapp-go="list:mine"');
  });
});

describe('the detail page', () => {
  const item = (over = {}) => ({
    item: film('Amber', { size: 2_000_000_000, seen: 1_700_000_000, progress: { position: 1353, duration: 5400 } }),
    folder: FILMS,
    known: true,
    lists: [],
    asleep: false,
    details: { plot: 'A lighthouse keeper and a storm.' },
    ...over,
  });
  const path = `/api/videos/item?path=${encodeURIComponent(film('Amber').path)}`;
  const info = `/api/fs/media/info?path=${encodeURIComponent(film('Amber').path)}`;
  /** Opens the page's ⋯ and picks an entry; returns it (null when the menu has none such). */
  const pick = (act) => {
    click(host, '[data-vapp-detail-more]');
    const entry = /** @type {HTMLElement | null} */ (host.root.querySelector(`.vapp-menu [data-vmenu="${act}"]`));
    entry?.click();
    return entry;
  };

  it('while the drive sleeps: no file is read and the page says so', async () => {
    answers[path] = () => item({ asleep: true });
    answers['/api/videos/lists'] = { lists: [{ id: 'mine', family: false, can_edit: true, items: [] }] };
    await h.detail(film('Amber').path);
    await shown(host);
    expect(host.heading.textContent).toBe('Amber');
    expect(host.body.textContent).toContain('Its drive is asleep');
    expect(host.body.textContent).toContain('A lighthouse keeper and a storm.');
    expect(calls.some((c) => c[1].startsWith('/api/fs/'))).toBe(false);
    expect(host.body.querySelector('[data-vapp-play="resume"]')?.textContent?.trim()).toBe('Resume at 22:33');
    click(host, '[data-vapp-play="resume"]');
    expect(host.open).toHaveBeenCalledWith(film('Amber').path, 'Amber.mkv', null, { from: 'resume' });
    click(host, '[data-vapp-play="start"]');
    expect(host.open).toHaveBeenLastCalledWith(film('Amber').path, 'Amber.mkv', null, { from: 'start' });
    pick('download');
    expect(host.download).toHaveBeenCalledWith(film('Amber').path, 'Amber.mkv');
    pick('files');
    expect(host.files).toHaveBeenCalledWith(FILMS);
    click(host, '[data-vapp-list="mine"]');
    await vi.waitFor(() =>
      expect(calls).toContainEqual([
        'POST',
        '/api/videos/lists/mine/items',
        { paths: [film('Amber').path], action: 'add' },
      ])
    );
    await shown(host);
    pick('watched');
    await vi.waitFor(() =>
      expect(calls).toContainEqual(['POST', '/api/videos/marks', { paths: [film('Amber').path], action: 'watched' }])
    );
  });

  it('while it is awake: the tracks and whether it plays as it is', async () => {
    answers[path] = () => item({ lists: ['4'] });
    answers['/api/videos/lists'] = {
      lists: [
        { id: 'mine', family: false, can_edit: true, items: [] },
        { id: 4, name: 'Friday nights', family: true, can_edit: true, items: [] },
        { id: 6, name: 'Summer', family: true, can_edit: true, items: [] },
      ],
    };
    answers[info] = {
      duration: 5400,
      video: { codec: 'hevc', width: 3840, height: 2160 },
      hdr: true,
      audio_streams: [{ language: 'eng' }, { language: 'ger' }],
      subtitle_streams: [{ language: 'fre' }],
      sidecar_subtitles: [],
      chapters: [{ start: 0 }, { start: 60 }],
      details: { year: 1999 },
    };
    await h.detail(film('Amber').path);
    await vi.waitFor(() => expect(host.body.textContent).toContain('3840×2160'));
    expect(host.body.textContent).toContain('1 h 30 min');
    expect(host.body.textContent).toContain('HDR');
    expect(host.body.textContent).toContain('English');
    expect(host.body.textContent).toContain('Chapters');
    expect(host.body.textContent).toContain('In: Friday nights');
    expect(host.body.querySelector('[data-vapp-plays]')?.textContent).toMatch(/as it is|converts it/);
    pick('family'); // the ⋯ entry opens the family lists' own menu
    expect(host.root.querySelector('[data-vmenu="list-remove"][data-vmenu-arg="4"]')).toBeTruthy();
    /** @type {HTMLElement} */ (host.root.querySelector('[data-vmenu="list-add"][data-vmenu-arg="6"]')).click();
    await vi.waitFor(() =>
      expect(calls).toContainEqual([
        'POST',
        '/api/videos/lists/6/items',
        { paths: [film('Amber').path], action: 'add' },
      ])
    );
    // the facts without tracks, and an episode's page links to its show
    expect(detail.trackFacts(null)).toEqual([]);
    expect(detail.clock(3725)).toBe('1:02:05');
    expect(detail.resumeAt({ position: 10, duration: 100 })).toBe(0);
    expect(detail.resumeAt({ position: 99, duration: 100 })).toBe(0);
    expect(detail.playsLine({ asleep: false, plays: { kind: 'hls', why: ['Because.'] } })).toContain('Because.');
    expect(detail.playsLine({ asleep: false, plays: null })).toBe('');
    const epPage = String(
      detail.detailHtml({ item: ep(1, 2, { progress: done }), folder: SHOW, lists: [] }, null, { asleep: false }, [])
    );
    expect(epPage).toContain('data-vapp-show="harbour lights"');
    expect(detail.detailEntries({ item: ep(1, 2, { progress: done }) }, [])[0].label).toBe('Mark as not watched');
    const failed = await detail.loadInfo({ asleep: false, item: film('Amber') }, async () => {
      throw new Error('gone');
    });
    expect(failed.plays.plays).toBeNull();
  });
});

describe('Video settings: folders', () => {
  const lib = (over = {}) => ({
    folders: [
      {
        path: '/mnt/user/media/Films',
        name: 'Films',
        parent: 'media',
        count: 12,
        state: 'reading',
        last_read: 1_700_000_000,
        errors: 2,
        kind: 'auto',
      },
      {
        path: '/mnt/user/media/TV',
        name: 'TV',
        parent: 'media',
        count: 30,
        state: 'waiting',
        last_read: 1_700_000_000,
        errors: 0,
        kind: 'shows',
      },
      {
        path: '/mnt/user/new',
        name: 'new',
        parent: 'user',
        count: 0,
        state: 'ok',
        last_read: null,
        errors: 0,
        kind: 'auto',
      },
      {
        path: '/mnt/user/docs',
        name: 'docs',
        parent: 'user',
        count: 0,
        state: 'ok',
        last_read: 1_700_000_000,
        errors: 0,
        kind: 'auto',
      },
    ],
    excluded: ['/mnt/user/private'],
    reading: { active: true, files: 1234, waiting: 1, folder: 'Films' },
    kib: { enabled: true, indexed: true },
    total: 42,
    why: '',
    kinds: {},
    can_manage: true,
    ...over,
  });

  it('an admin sees the state, adds, removes, reads again and says what a folder holds', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    let n = 0;
    answers['/api/videos/library'] = () =>
      n++ ? lib({ reading: { active: false, files: 0, waiting: 0, folder: '' } }) : lib();
    host.settings.click();
    await vi.waitFor(() => expect(host.body.querySelector('[data-vset-sec="folders"]')).not.toBeNull());
    expect(host.heading.textContent).toBe('Cinema settings');
    expect(host.settings.getAttribute('aria-pressed')).toBe('true');
    const text = host.body.textContent || '';
    expect(text).toContain('Reading Films… Files read so far: 1234.');
    expect(text).toContain('Reading now');
    expect(text).toContain('Waiting for its drive to wake');
    expect(text).toContain('Not read yet');
    expect(text).toContain('Files it could not read: 2');
    expect(text).toContain('Holds: TV shows');
    expect(text).toContain('Folders with no videos (1)');
    expect(text).toContain('Never read (1)');
    // the folder being read offers no "Read again" in its ⋯ menu, only what it holds and Stop reading
    const menu = () => [...document.querySelectorAll('.vapp-menu [data-vmenu]')];
    click(host, '[data-vlib-more="/mnt/user/media/Films"]');
    expect(menu().map((b) => b.textContent)).toEqual([
      'Kiboto guesses from the names',
      'Films',
      'TV shows',
      'Home videos',
      'Stop reading',
    ]);
    expect(document.querySelector('.vapp-menu [aria-checked="true"]')?.textContent).toContain('Kiboto guesses');
    /** @type {HTMLElement} */ (document.querySelector('.vapp-menu [data-vmenu-arg="films"]')).click();
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toContainEqual(['PUT', '/api/videos/library/kind', { path: '/mnt/user/media/Films', kind: 'films' }]);
    expect(document.querySelector('.vapp-menu')).toBeNull();
    // while Kib reads, the view asks again by itself
    await vi.advanceTimersByTimeAsync(library.POLL_MS);
    expect(calls.filter((c) => c[1] === '/api/videos/library').length).toBe(2);
    expect(host.body.querySelector('[data-vset-pill]')?.textContent).toBe('4 folders · 42 videos');
    await vi.advanceTimersByTimeAsync(library.POLL_MS * 2);
    expect(calls.filter((c) => c[1] === '/api/videos/library').length).toBe(2);

    const pick = (path, act) => {
      click(host, `[data-vlib-more="${path}"]`);
      /** @type {HTMLElement} */ (document.querySelector(`.vapp-menu [data-vmenu="${act}"]`)).click();
    };
    pick('/mnt/user/media/TV', 'read');
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toContainEqual([
      'POST',
      '/api/ai/index/sync',
      {
        path: '/mnt/user/media/TV',
        paths: ['/mnt/user/media/TV'],
        recursive: true,
        background: true,
        respect_standby: true,
      },
    ]);
    click(host, '[data-vlib-read-all]');
    await vi.advanceTimersByTimeAsync(0);
    expect(calls.at(-2)?.[2]?.paths?.length).toBe(4);
    pick('/mnt/user/new', 'remove');
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toContainEqual([
      'POST',
      '/api/ai/folders',
      { action: 'remove', target: 'watched', path: '/mnt/user/new' },
    ]);
    // add: File Explorer's folder picker when there is one, else a prompt
    /** @type {any} */ (window).openFolderBrowser = (_start, done) => done('/mnt/user/clips/');
    click(host, '[data-vlib-add]');
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toContainEqual([
      'POST',
      '/api/ai/folders',
      { action: 'add', target: 'watched', path: '/mnt/user/clips' },
    ]);
    delete (/** @type {any} */ (window).openFolderBrowser);
    promptAnswer = '/mnt/user/more';
    click(host, '[data-vlib-add]');
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toContainEqual([
      'POST',
      '/api/ai/folders',
      { action: 'add', target: 'watched', path: '/mnt/user/more' },
    ]);
    // the Settings button again goes back
    host.settings.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(h.view).toBe('home');
  });

  it('someone who does not manage Kib sees the list without buttons', async () => {
    answers['/api/videos/library'] = lib({
      can_manage: false,
      reading: { active: false, files: 0, waiting: 2, folder: '' },
    });
    await h.settings();
    await shown(host);
    expect(host.body.querySelector('[data-vlib-readonly]')).toBeTruthy();
    expect(host.body.querySelector('[data-vlib-add],[data-vlib-more],[data-vlib-read-all]')).toBeNull();
    expect(host.body.textContent).toContain('Holds: TV shows');
    expect(host.body.textContent).toContain('Folders waiting for a drive to wake: 2.');
  });

  it('first run: the reason there is nothing yet, in words', async () => {
    answers['/api/videos/library'] = lib({
      folders: [],
      excluded: [],
      total: 0,
      why: 'no_folders',
      reading: { active: false },
    });
    await h.settings();
    await shown(host);
    expect(host.body.querySelector('[data-vlib-why="no_folders"]')?.textContent).toContain('Add the folders');
    expect(library.whyText('nope', true)).toBe('');
    expect(library.ago(0)).toBe('');
    expect(library.ago(Date.now() / 1000 - 3 * 86400)).toContain('3 days ago');
    expect(library.ago(Date.now() / 1000 - 5)).toMatch(/minute|now/);
  });
});

describe('Home: tiles, Up next banner, library line and rows (vidui-a)', () => {
  const tiles = () => import('../components/videos/videos-tiles.js');
  const posterFilm = (title, over = {}) =>
    film(title, { art: 'poster', poster_url: `/api/videos/art?id=${title}`, ...over });
  const show = (over = {}) => ({
    key: 'lantern street',
    kind: 'show',
    name: 'Lantern Street',
    count: 3,
    unwatched: 3,
    first: { season: 1, episode: 7 },
    last: { season: 1, episode: 9 },
    poster_url: '/api/videos/art?id=t2&kind=poster',
    backdrop_url: '/api/videos/art?id=t2&kind=backdrop',
    art: 'poster',
    ...over,
  });
  const resumeEp = ep(4, 2, {
    title: 'Second Light',
    position: 600,
    duration: 1680,
    finished: false,
    updated: 9,
    plot: 'The family gathers at the pier house.',
    backdrop_url: '/api/videos/art?id=t1&kind=backdrop',
  });
  const status = (over = {}) => ({
    folders: 3,
    videos: 1240,
    asleep: [],
    reading: { active: false, files: 0, folder: '' },
    ...over,
  });

  it('a row is tall only when every tile has a real poster; one frame grab makes it all wide', async () => {
    const m = await tiles();
    expect(m.rowShape([posterFilm('Amber'), posterFilm('Birch')])).toBe('tall');
    expect(m.rowShape([posterFilm('Amber'), film('Birch', { art: 'frame' })])).toBe('wide');
    expect(m.rowShape([posterFilm('Amber', { kind: 'episode' })])).toBe('wide'); // episodes are wide
    expect(m.rowShape([])).toBe('wide');
    const tall = String(homeMod.homeHtml({ new_films: [posterFilm('Amber'), posterFilm('Birch')], indexed: true }));
    expect(tall).toContain('class="vapp-row is-tall"');
    expect(tall).not.toContain('vapp-poster is-wide');
    const mixed = document.createElement('div');
    mixed.innerHTML = String(
      homeMod.homeHtml({ new_films: [posterFilm('Amber'), film('Birch', { art: 'frame' })], indexed: true })
    );
    const row = /** @type {HTMLElement} */ (mixed.querySelector('[data-vapp-row="new-films"]'));
    expect(row.className).toBe('vapp-row is-wide');
    expect(row.querySelectorAll('.vapp-poster.is-wide')).toHaveLength(2); // never both shapes in one row
    // Up next and new episodes are always wide; a wide tile takes the wide picture first
    const up = document.createElement('div');
    up.innerHTML = String(homeMod.homeHtml({ up_next: [resumeEp], new_shows: [show()], indexed: true }));
    expect(up.querySelector('[data-vapp-row="up"]')?.className).toBe('vapp-row is-wide');
    expect(up.querySelector('[data-vapp-row="new-shows"] img')?.getAttribute('src')).toContain('kind=backdrop');
  });

  it('two lines under every tile, minutes left kept, the whole text in the tooltip', async () => {
    const m = await tiles();
    expect(m.metaLine(resumeEp)).toBe('S4 E2 · 18 min left');
    expect(m.metaLine(ep(1, 7, { title: 'Seeker Camp', next: true }))).toBe('Next: S1 E7 · Seeker Camp');
    expect(m.metaLine(ep(1, 3, { title: 'Tide' }))).toBe('S1 E3 · Tide');
    expect(m.metaLine(film('Saltmarsh', { year: 2021, progress: { position: 3540, duration: 6000 } }))).toBe(
      '2021 · 41 min left'
    );
    expect(
      m.metaLine(film('Copper Bay', { year: 2019, progress: { position: 6720, duration: 6720, finished: true } }))
    ).toBe('2019 · 1 h 52 min');
    expect(m.metaLine(film('Short', { year: null, progress: done }), 'Films')).toBe('2 min');
    const clip = { path: '/p/VID_1.mp4', name: 'VID_1.mp4', kind: 'home', position: 10, duration: 130 };
    expect(m.metaLine(clip, 'DCIM')).toBe('Home video · 2 min left');
    expect(m.metaLine({ ...clip, position: null }, 'DCIM')).toBe('DCIM');
    expect(m.addedLine(show())).toBe('S1 E7–E9 added');
    expect(m.addedLine(show({ last: { season: 2, episode: 2 } }))).toBe('S1 E7 – S2 E2 added');
    expect(m.addedLine(show({ count: 1, last: { season: 1, episode: 7 } }))).toBe('S1 E7 added');
    const box = document.createElement('div');
    box.innerHTML = String(m.cardHtml(resumeEp, '', { shape: 'wide' }));
    expect(box.querySelector('.vapp-name')?.textContent).toBe('Harbour Lights');
    expect(box.querySelector('.vapp-sub')?.textContent).toBe('S4 E2 · 18 min left');
    expect(box.querySelector('.vapp-card')?.getAttribute('title')).toBe('Harbour Lights · S4 E2 · 18 min left');
    expect(box.querySelector('.vapp-fill')?.getAttribute('data-pct')).toBe('40');
    box.innerHTML = String(m.newShowHtml(show()));
    expect(box.querySelector('.vapp-new')?.textContent).toBe('3 new');
    expect(box.querySelector('.vapp-sub')?.textContent).toBe('S1 E7–E9 added');
    expect(box.querySelector('[data-vapp-show="lantern street"]')).not.toBeNull();
    box.innerHTML = String(m.newShowHtml(show({ unwatched: 0 })));
    expect(box.querySelector('.vapp-new')).toBeNull();
    box.innerHTML = String(m.cardHtml(ep(1, 7, { next: true }), '', { shape: 'wide' }));
    expect(box.querySelector('.vapp-new')?.textContent).toBe('Next');
  });

  it('a tile without a picture is a title card on the neutral surface', async () => {
    const m = await tiles();
    const box = document.createElement('div');
    box.innerHTML = String(m.cardHtml(film('The Ninth Winter', { poster_url: null }), '', { shape: 'tall' }));
    const poster = /** @type {HTMLElement} */ (box.querySelector('.vapp-poster'));
    expect(poster.classList.contains('is-plain')).toBe(true);
    expect(poster.querySelector('img')).toBeNull();
    expect(poster.querySelector('.vapp-tcard-title')?.textContent).toBe('The Ninth Winter');
    expect(poster.querySelector('use')?.getAttribute('href')).toContain('zi-video');
    expect(poster.getAttribute('style')).toBeNull(); // no colour wash
    box.innerHTML = String(m.showCardHtml({ key: 'q', name: 'Quiet Rivers', count: 8, watched: 0 }));
    expect(box.querySelector('.vapp-tcard-title')?.textContent).toBe('Quiet Rivers');
    expect(box.querySelector('use')?.getAttribute('href')).toContain('zi-tv');
    // with a picture: the card stays under it, for while it loads or when its drive sleeps
    box.innerHTML = String(m.cardHtml(posterFilm('Amber')));
    expect(box.querySelector('.vapp-poster.is-plain')).toBeNull();
    expect(box.querySelector('img + .vapp-tcard, .vapp-tcard + img')).not.toBeNull();
  });

  it('the Up next banner: the first video, Resume and details; none when nothing waits', async () => {
    const box = document.createElement('div');
    box.innerHTML = String(homeMod.homeHtml({ up_next: [resumeEp, film('Amber')], indexed: true }));
    const spot = /** @type {HTMLElement} */ (box.querySelector('[data-vapp-spot]'));
    expect(spot.querySelector('.vapp-spot-title')?.textContent).toBe('Harbour Lights');
    expect(spot.querySelector('.vapp-spot-meta')?.textContent).toBe('S4 E2 · Second Light · 18 min left');
    expect(spot.querySelector('.vapp-spot-plot')?.textContent).toBe('The family gathers at the pier house.');
    expect(spot.querySelector('img')?.getAttribute('src')).toContain('kind=backdrop');
    const resume = /** @type {HTMLElement} */ (spot.querySelector('.vapp-spot-btn.is-primary'));
    expect(resume.textContent).toContain('Resume S4 E2');
    expect(resume.dataset.vappOpen).toBe(resumeEp.path);
    expect(spot.querySelector('[data-vapp-show="harbour lights"]')?.textContent).toBe('Show details');
    expect(spot.querySelector('video, [autoplay]')).toBeNull(); // nothing plays by itself
    // the same video is also the row's first tile (what a narrow window shows instead)
    expect(box.querySelector('[data-vapp-row="up"] .vapp-item')?.getAttribute('data-vapp-item')).toBe(resumeEp.path);
    const m = await tiles();
    const filmSpot = String(m.spotHtml(film('Saltmarsh', { year: 2021, position: 2472, duration: 6000 })));
    expect(filmSpot).toContain('Resume at 41:12');
    expect(filmSpot).toContain(`data-vapp-detail="${film('Saltmarsh').path}"`);
    expect(String(m.spotHtml(ep(1, 7, { next: true, show_key: 'x' })))).toContain('Play S1 E7');
    expect(String(m.spotHtml(film('Cobalt')))).toContain('>Play<');
    expect(String(homeMod.homeHtml({ up_next: [], new_films: [film('Amber')], indexed: true }))).not.toContain(
      'data-vapp-spot'
    );
    // in the window: Resume plays, Show details opens the show
    answers['/api/videos/home'] = { up_next: [resumeEp], indexed: true, counts: { films: 0, shows: 1, home: 0 } };
    answers['/api/videos/show?key=harbour%20lights'] = { key: 'harbour lights', name: 'Harbour Lights', seasons: [] };
    await h.home();
    await shown(host);
    click(host, '.vapp-spot-btn.is-primary');
    expect(host.open).toHaveBeenCalledWith(resumeEp.path, resumeEp.name, null, {});
    click(host, '.vapp-spot [data-vapp-show]');
    await vi.waitFor(() => expect(h.view).toBe('show'));
  });

  it('the library line: folders, videos, reading, drives asleep, and who can add folders', async () => {
    const m = await tiles();
    const box = document.createElement('div');
    box.innerHTML = String(m.statusHtml(status({ asleep: ['Films'] }), true));
    const line = /** @type {HTMLElement} */ (box.querySelector('.vapp-status-line'));
    expect(line.textContent).toMatch(/3 folders · 1,?240 videos/);
    expect(line.textContent).toContain('Films is on a sleeping drive: its new videos appear when the drive wakes.');
    expect(line.querySelector('[data-vapp-go="settings"]')?.textContent).toBe('Choose folders');
    box.innerHTML = String(
      m.statusHtml(status({ asleep: ['Films', 'TV'], reading: { active: true, files: 7, folder: 'TV' } }), false)
    );
    expect(box.textContent).toContain('Folders on sleeping drives: 2.');
    expect(box.textContent).toContain('Reading TV… Files read so far: 7.');
    expect(box.textContent).toContain('Ask an admin to add folders');
    expect(box.querySelector('[data-vapp-go]')).toBeNull();
    expect(box.querySelector('.vapp-dot.is-reading')).not.toBeNull();
    expect(box.querySelector('[data-vapp-status-open] [aria-hidden="true"]:not(svg)')?.textContent).toBe('2');
    expect(box.querySelector('[data-vapp-status-open] .sr-only')?.textContent).toContain('Library status: ');
    expect(m.statusHtml(null, true)).toBe('');
    // the phone button opens the same words as a sheet; Choose folders goes to Video settings
    answers['/api/videos/home'] = {
      up_next: [film('Amber')],
      status: status({ asleep: ['Films'] }),
      can_manage: true,
      indexed: true,
    };
    answers['/api/videos/library'] = { folders: [], can_manage: true };
    await h.home();
    await shown(host);
    click(host, '[data-vapp-status-open]');
    const sheet = /** @type {HTMLElement} */ (host.root.querySelector('.vapp-menu'));
    expect(sheet.textContent).toContain('Library status');
    expect(sheet.textContent).toContain('Films is on a sleeping drive');
    /** @type {HTMLElement} */ (sheet.querySelector('[data-vmenu="folders"]')).click();
    await vi.waitFor(() => expect(h.view).toBe('settings'));
    // someone who can't add folders gets the words and no button; focus goes into the sheet
    answers['/api/videos/home'] = { up_next: [film('Amber')], status: status(), can_manage: false, indexed: true };
    await h.home();
    await shown(host);
    click(host, '[data-vapp-status-open]');
    const words = /** @type {HTMLElement} */ (host.root.querySelector('.vapp-menu'));
    expect(words.querySelector('[data-vmenu]')).toBeNull();
    expect(words.textContent).toContain('Ask an admin to add folders');
    expect(document.activeElement).toBe(words.querySelector('.vapp-menu-sheet'));
  });

  it('a row is one Tab stop; the arrow keys move inside it, the arrow buttons scroll it', async () => {
    answers['/api/videos/home'] = {
      up_next: [
        film('Amber', { position: 9, duration: 99 }),
        film('Birch', { position: 9, duration: 99 }),
        film('Cobalt', { position: 9, duration: 99 }),
      ],
      new_films: [posterFilm('Dune'), posterFilm('Elm')],
      indexed: true,
    };
    await h.home();
    await shown(host);
    const row = /** @type {HTMLElement} */ (host.body.querySelector('[data-vapp-row="up"]'));
    const cards = /** @type {HTMLElement[]} */ ([...row.querySelectorAll('.vapp-card')]);
    expect(cards.map((c) => c.tabIndex)).toEqual([0, -1, -1]);
    expect([...row.querySelectorAll('.vapp-more')].every((b) => /** @type {HTMLElement} */ (b).tabIndex === -1)).toBe(
      true
    );
    expect(row.dataset.sideWatch).toBe('1'); // the side-scroll cue follows the row
    const other = /** @type {HTMLElement} */ (host.body.querySelector('[data-vapp-row="new-films"] .vapp-card'));
    expect(other.tabIndex).toBe(0); // each row has its own stop
    const key = (el, k) => el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }));
    cards[0].focus();
    key(cards[0], 'ArrowRight');
    expect(document.activeElement).toBe(cards[1]);
    expect(cards.map((c) => c.tabIndex)).toEqual([-1, 0, -1]);
    key(cards[1], 'End');
    expect(document.activeElement).toBe(cards[2]);
    key(cards[2], 'ArrowRight'); // the end stays the end
    expect(document.activeElement).toBe(cards[2]);
    key(cards[2], 'Home');
    expect(document.activeElement).toBe(cards[0]);
    key(cards[0], 'ArrowLeft');
    expect(document.activeElement).toBe(cards[0]);
    cards[2].focus(); // a click or Tab into another tile moves the stop there
    expect(cards.map((c) => c.tabIndex)).toEqual([-1, -1, 0]);
    // the arrow buttons scroll the row only (no scrollIntoView)
    row.scrollBy = vi.fn();
    Object.defineProperty(row, 'clientWidth', { value: 400, configurable: true });
    /** @type {HTMLElement} */ (host.body.querySelector('[data-vapp-row="up"] ~ .vapp-arrow.is-end')).click();
    expect(row.scrollBy).toHaveBeenCalledWith({ left: 340, behavior: 'smooth' });
    /** @type {HTMLElement} */ (host.body.querySelector('[data-vapp-row="up"] ~ .vapp-arrow.is-start')).click();
    expect(row.scrollBy).toHaveBeenLastCalledWith({ left: -340, behavior: 'smooth' });
    const rows = await import('../components/videos/videos-rows.js');
    const bare = document.createElement('ul');
    bare.scrollLeft = 0;
    rows.scrollRow(bare, 1);
    expect(bare.scrollLeft).toBeGreaterThanOrEqual(0);
    // a tile that is cut off at the edge is scrolled into the row's view
    const view = { left: 0, right: 300 };
    row.getBoundingClientRect = () => /** @type {DOMRect} */ (view);
    row.scrollLeft = 0;
    cards[2].getBoundingClientRect = () => /** @type {DOMRect} */ ({ left: 280, right: 520 });
    rows.keepInView(row, cards[2]);
    expect(row.scrollLeft).toBe(228);
    // drawn again: the old rows are let go
    h.destroy();
    expect(row.dataset.sideWatch).toBeUndefined();
    h = homeMod.createHome(host);
  });

  it('Up next: Go to show for an episode; a poster in a wide tile is shown whole', async () => {
    const acts = actions
      .menuEntries({ item: ep(1, 2, { show_key: 'harbour lights' }), where: 'continue' })
      .map((e) => e.act);
    expect(acts.slice(0, 4)).toEqual(['play', 'details', 'show', 'watched']);
    expect(acts).toContain('hide');
    answers['/api/videos/home'] = {
      up_next: [ep(1, 2, { show_key: 'harbour lights', position: 5, duration: 50 })],
      indexed: true,
    };
    answers['/api/videos/lists'] = { lists: [] };
    answers['/api/videos/show?key=harbour%20lights'] = { key: 'harbour lights', name: 'Harbour Lights', seasons: [] };
    await h.home();
    await shown(host);
    const poster = /** @type {HTMLElement} */ (host.body.querySelector('[data-vapp-row="up"] .vapp-poster'));
    const img = document.createElement('img');
    Object.defineProperty(img, 'naturalWidth', { value: 342 });
    Object.defineProperty(img, 'naturalHeight', { value: 513 });
    poster.append(img);
    img.dispatchEvent(new Event('load'));
    expect(poster.classList.contains('is-tall-art')).toBe(true);
    click(host, '[data-vapp-row="up"] [data-vapp-more]');
    await vi.waitFor(() => expect(host.root.querySelector('[data-vmenu="show"]')).toBeTruthy());
    /** @type {HTMLElement} */ (host.root.querySelector('[data-vmenu="show"]')).click();
    await vi.waitFor(() => expect(h.view).toBe('show'));
  });
});

describe('search', () => {
  it('groups shows, films, episodes, home videos and spoken words', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    answers['/api/videos/search?q=harbour'] = {
      groups: {
        shows: [{ key: 'harbour lights', name: 'Harbour Lights', count: 3, watched: 0 }],
        films: [film('Harbour Film')],
        episodes: [ep(1, 1)],
        home: [{ path: '/p/harbour.mp4', name: 'harbour.mp4', kind: 'home' }],
      },
      items: [],
      spoken: [film('Quiet Talk')],
    };
    answers['/api/videos/search?q=harbourx'] = {
      groups: { shows: [], films: [], episodes: [], home: [] },
      items: [],
      spoken: [],
    };
    host.search.value = 'harbour';
    host.search.dispatchEvent(new Event('input'));
    await vi.advanceTimersByTimeAsync(homeMod.SEARCH_DELAY_MS + 1);
    expect(host.heading.textContent).toBe('Results for “harbour”');
    for (const word of ['TV shows', 'Films', 'Episodes', 'Home videos', 'Said in these videos', 'Quiet Talk']) {
      expect(host.body.textContent).toContain(word);
    }
    host.search.value = 'harbourx';
    host.search.dispatchEvent(new Event('input'));
    await vi.advanceTimersByTimeAsync(homeMod.SEARCH_DELAY_MS + 1);
    expect(host.body.textContent).toContain('No video matches that');
    expect(h.trail).toEqual(['home']); // typing more replaces the results, it doesn't stack them
    host.back.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(host.search.value).toBe('');
  });
});

describe('detail and show pages, browse grids and home videos (vidui-b)', () => {
  const amber = (over = {}) => ({
    item: film('Amber', { size: 2_000_000_000, seen: 1_700_000_000, rating: 'PG-13', ...over }),
    folder: FILMS,
    lists: [],
    asleep: true,
    details: { plot: 'A storm.', genres: ['Drama'], backdrop_url: '/api/videos/art?id=a&kind=backdrop' },
  });
  const LISTS = [
    { id: 'mine', family: false, can_edit: true, items: [] },
    { id: 4, name: 'Friday nights', family: true, can_edit: true, items: [] },
  ];
  const page = (d, info = null, lists = LISTS, opts = {}) => {
    const el = document.createElement('div');
    el.innerHTML = String(detail.detailHtml(d, info, { asleep: d.asleep, plays: null }, lists, opts));
    return el;
  };
  const buttons = (el) => [...el.querySelectorAll('.vapp-actions.is-head > button')];

  it('one primary button, at most two more and a ⋯; the rest is in the ⋯ menu, each only when allowed', () => {
    const resuming = page(amber({ progress: { position: 1353, duration: 5400 } }));
    const btns = buttons(resuming);
    expect(btns.filter((b) => b.classList.contains('is-primary')).length).toBe(1);
    expect(btns[0].classList.contains('is-primary')).toBe(true);
    expect(btns.map((b) => b.textContent?.trim())).toEqual([
      'Resume at 22:33',
      'Play from the start',
      'Add to My list',
      '',
    ]);
    expect(btns.at(-1)?.getAttribute('aria-label')).toBe('More actions');
    expect(btns.at(-1)?.hasAttribute('data-vapp-detail-more')).toBe(true);
    // not started, no My list: Play and ⋯ only
    expect(buttons(page(amber(), null, [])).map((b) => b.textContent?.trim())).toEqual(['Play', '']);
    // the ⋯ menu: everything else; family lists, subtitles and the offline copy only when allowed
    const acts = (d, lists = LISTS) => detail.detailEntries(d, lists).map((e) => e.act);
    expect(acts(amber())).toEqual(['watched', 'family', 'files', 'download']);
    expect(acts(amber(), [{ id: 4, family: true, can_edit: false }])).toEqual(['watched', 'files', 'download']);
    expect(acts({ ...amber(), subtitles_online: true, offline: { copy: null, job: null } })).toEqual([
      'watched',
      'family',
      'files',
      'download',
      'subs',
      'off-save',
    ]);
    expect(acts(amber({ progress: done }))[0]).toBe('unwatched');
    // the header: backdrop behind it, title, one line of facts with the rating and genres
    expect(resuming.querySelector('.vapp-head.has-art .vapp-backdrop')).not.toBeNull();
    expect(resuming.querySelector('.vapp-title')?.textContent).toBe('Amber');
    expect(resuming.querySelector('.vapp-metaline')?.textContent?.replace(/\s+/g, ' ').trim()).toBe(
      '2000 · 1 h 30 min · PG-13 · Drama'
    );
  });

  it('the file facts are collapsed; tracks only while awake; the section stays open across a repaint', async () => {
    const asleep = page(amber());
    const facts = /** @type {HTMLDetailsElement} */ (asleep.querySelector('details[data-vapp-facts]'));
    expect(facts.open).toBe(false);
    expect(facts.querySelector('summary')?.textContent).toBe('Details');
    expect(facts.textContent).toContain('Amber.mkv');
    expect(facts.textContent).not.toContain('Picture');
    expect(facts.querySelector('[data-vapp-plays]')?.textContent).toContain('Its drive is asleep');
    const info = { duration: 5400, video: { codec: 'h264', width: 1920, height: 1080 } };
    const awake = page({ ...amber(), asleep: false }, info, LISTS, { open: true });
    expect(/** @type {HTMLDetailsElement} */ (awake.querySelector('details[data-vapp-facts]')).open).toBe(true);
    expect(awake.querySelector('.vapp-facts')?.textContent).toContain('1920×1080');
    // in the window: opened by the person, it stays open when the tracks arrive and the page is drawn again
    let release = () => {};
    answers[`/api/videos/item?path=${encodeURIComponent(film('Amber').path)}`] = () => ({ ...amber(), asleep: false });
    answers[`/api/fs/media/info?path=${encodeURIComponent(film('Amber').path)}`] = () =>
      new Promise((ok) => (release = () => ok(info)));
    answers['/api/videos/lists'] = { lists: LISTS };
    await h.detail(film('Amber').path);
    await shown(host);
    const box = /** @type {HTMLDetailsElement} */ (host.body.querySelector('details[data-vapp-facts]'));
    box.open = true;
    box.dispatchEvent(new Event('toggle'));
    release();
    await vi.waitFor(() => expect(host.body.textContent).toContain('1920×1080'));
    expect(/** @type {HTMLDetailsElement} */ (host.body.querySelector('details[data-vapp-facts]')).open).toBe(true);
  });

  it("an episode's page: S2 E4 · title, all episodes of its show; Hide spoilers hides an unwatched episode's plot", () => {
    const d = {
      item: ep(2, 4, { title: 'Fog Bell', art: 'frame', poster_url: '/api/videos/poster?path=x' }),
      folder: SHOW,
      lists: [],
      asleep: true,
      details: { plot: 'The bell rings.' },
    };
    const open = page(d);
    expect(open.querySelector('.vapp-title')?.textContent).toBe('Harbour Lights');
    expect(open.querySelector('.vapp-epline')?.textContent).toBe('S2 E4 · Fog Bell');
    expect(open.querySelector('[data-vapp-show="harbour lights"]')?.textContent).toBe('All episodes of Harbour Lights');
    expect(open.querySelector('.vapp-plot')?.textContent).toBe('The bell rings.');
    const hidden = page(d, null, [], { spoilers: true });
    expect(hidden.querySelector('[data-vapp-plot-hidden]')).not.toBeNull();
    expect(hidden.textContent).not.toContain('The bell rings.');
    expect(hidden.querySelector('.vapp-poster.is-hero.is-spoiler')).not.toBeNull(); // its own frame
    // watched: nothing to spoil; the show's real poster is never blurred
    const seen = page({ ...d, item: { ...d.item, progress: done } }, null, [], { spoilers: true });
    expect(seen.querySelector('.vapp-plot')?.textContent).toBe('The bell rings.');
    const poster = page({ ...d, item: { ...d.item, art: 'poster' } }, null, [], { spoilers: true });
    expect(poster.querySelector('.is-spoiler')).toBeNull();
  });

  it('the show page: backdrop behind the header, episode rows with their own picture, progress and ticks; Hide spoilers on and off', async () => {
    const still = (n) => `/api/videos/poster?path=e${n}`;
    const show = {
      key: 'harbour lights',
      name: 'Harbour Lights',
      year: 2019,
      backdrop_url: '/api/videos/art?id=h&kind=backdrop',
      poster_url: '/api/videos/art?id=h&kind=poster',
      seasons: [
        {
          season: 1,
          episodes: [
            ep(1, 1, { progress: { ...done, duration: 2880 }, still_url: still(1), poster_url: '/show.jpg' }),
            ep(1, 2, { progress: { position: 600, duration: 1200 }, still_url: still(2) }),
            ep(1, 3, { still_url: still(3) }),
          ],
        },
      ],
      next: ep(1, 2),
      next_how: 'resume',
    };
    answers['/api/videos/show?key=harbour%20lights'] = () => show;
    await h.show('harbour lights');
    await shown(host);
    expect(host.body.querySelector('.vapp-head.has-art > .vapp-backdrop')).not.toBeNull();
    const rows = [...host.body.querySelectorAll('.vapp-ep')];
    const img = (r) => r.querySelector('.vapp-poster.is-wide.is-ep img')?.getAttribute('src') || '';
    expect(rows.map(img).map((src) => src.split('&')[0])).toEqual([still(1), still(2), still(3)]); // not the show's poster
    expect(rows[0].querySelector('.vapp-sub')?.textContent).toBe('48 min');
    expect(rows[0].querySelector('.vapp-ep-state.is-done')?.textContent).toBe('Watched');
    expect(rows[1].querySelector('.vapp-fill')?.getAttribute('data-pct')).toBe('50');
    expect(rows[1].querySelector('.vapp-sub')?.textContent).toBe('20 min');
    expect(rows[1].querySelector('.vapp-ep-state.is-left')?.textContent).toBe('10 min left');
    expect(rows[2].querySelector('.vapp-ep-title')?.textContent).toBe('3 · Tide 1.3');
    expect(host.body.querySelectorAll('.is-spoiler').length).toBe(0); // off by default
    const box = /** @type {HTMLInputElement} */ (host.body.querySelector('[data-vapp-spoilers]'));
    expect(box.checked).toBe(false);
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    // the episodes not watched yet are blurred under "Not seen yet"; the watched one is not
    const blurred = [...host.body.querySelectorAll('.vapp-ep .is-spoiler')].map((p) =>
      p.closest('.vapp-ep')?.getAttribute('data-vapp-item')
    );
    expect(blurred).toEqual([ep(1, 2).path, ep(1, 3).path]);
    expect(host.body.querySelector('.vapp-unseen')?.textContent).toBe('Not seen yet');
    await vi.waitFor(() =>
      expect(calls).toContainEqual([
        'PUT',
        '/api/auth/me/preferences',
        { videos: { sort: 'added', show: 'all', density: 'comfortable', spoilers: true } },
      ])
    );
    expect(document.activeElement?.hasAttribute('data-vapp-spoilers')).toBe(true);
    const again = /** @type {HTMLInputElement} */ (host.body.querySelector('[data-vapp-spoilers]'));
    again.checked = false;
    again.dispatchEvent(new Event('change', { bubbles: true }));
    expect(host.body.querySelectorAll('.is-spoiler').length).toBe(0);
    // ⋯ holds Mark season as watched
    expect(showMod.showEntries(show, 1)).toEqual([{ act: 'season-watched', label: 'Mark season as watched' }]);
    const allDone = { ...show, seasons: [{ season: 1, episodes: [ep(1, 1, { progress: done })] }] };
    expect(showMod.showEntries(allDone, 1)[0].act).toBe('season-unwatched');
  });

  it('browse toolbar: rating sort, a genre filter, the count, and Compact kept with the person', async () => {
    const items = [
      film('Cobalt', { rating: 'R', age: 17, genres: ['Drama'], art: 'poster' }),
      film('Amber', { rating: 'G', age: 0, genres: ['Family', 'Drama'], art: 'poster' }),
      film('Birch', { art: 'poster' }),
    ];
    expect(sections.arrange(items, 'films', { sort: 'rating', show: 'all' }).map((i) => i.title)).toEqual([
      'Amber',
      'Cobalt',
      'Birch',
    ]);
    expect(sections.genresIn(items)).toEqual(['Drama', 'Family']);
    expect(sections.countText('shows', 3, 3)).toBe('TV shows: 3');
    expect(sections.countText('home', 1, 4)).toBe('Home videos: 1 of 4');
    expect(sections.gridShape(items, 'films')).toBe('tall');
    expect(sections.gridShape([...items, film('Dune')], 'films')).toBe('wide'); // one frame grab: all wide
    expect(sections.gridShape([{ art: 'poster' }], 'home')).toBe('wide');
    answers['/api/videos/section?kind=films'] = { kind: 'films', items };
    await h.section('films');
    await shown(host);
    expect(host.body.querySelector('.vapp-row.is-grid.is-tall')).not.toBeNull();
    expect(host.body.querySelector('.vapp-total')?.textContent).toBe('Films: 3');
    const sort = /** @type {HTMLSelectElement} */ (host.body.querySelector('[data-vapp-sort]'));
    expect([...sort.options].map((o) => o.value)).toEqual(['added', 'name', 'year', 'rating', 'watched']);
    click(host, '[data-vapp-filters]');
    const menu = /** @type {HTMLElement} */ (host.root.querySelector('.vapp-menu'));
    expect([...menu.querySelectorAll('.vapp-menu-group')].map((g) => g.textContent)).toEqual(['Genre']);
    expect(menu.querySelector('[data-vmenu="genre"][data-vmenu-arg=""]')?.getAttribute('aria-checked')).toBe('true');
    /** @type {HTMLElement} */ (menu.querySelector('[data-vmenu="genre"][data-vmenu-arg="Family"]')).click();
    expect([...host.body.querySelectorAll('[data-vapp-detail]')].length).toBe(1);
    expect(host.body.querySelector('.vapp-total')?.textContent).toBe('Films: 1 of 3');
    expect(document.activeElement?.hasAttribute('data-vapp-filters')).toBe(true);
    click(host, '[data-vapp-filters]');
    expect(host.root.querySelector('[data-vmenu="genre"][data-vmenu-arg="Family"]')?.getAttribute('role')).toBe(
      'menuitemradio'
    );
    /** @type {HTMLElement} */ (host.root.querySelector('[data-vmenu="genre"][data-vmenu-arg=""]')).click();
    expect([...host.body.querySelectorAll('[data-vapp-detail]')].length).toBe(3);
    // Compact: smaller tiles, kept with the person's account
    expect(host.body.querySelector('[data-vapp-density]')?.getAttribute('aria-pressed')).toBe('false');
    click(host, '[data-vapp-density]');
    expect(host.body.querySelector('.vapp-row.is-grid.is-compact')).not.toBeNull();
    expect(host.body.querySelector('[data-vapp-density]')?.getAttribute('aria-pressed')).toBe('true');
    await vi.waitFor(() =>
      expect(calls).toContainEqual([
        'PUT',
        '/api/auth/me/preferences',
        { videos: { sort: 'added', show: 'all', density: 'compact', spoilers: false } },
      ])
    );
    // TV shows: frame-grab shows make the grid wide
    answers['/api/videos/section?kind=shows'] = {
      kind: 'shows',
      shows: [{ key: 'a', name: 'Alder', count: 2, watched: 0, art: 'frame', genres: ['Drama'] }],
    };
    await h.section('shows');
    await shown(host);
    expect(host.body.querySelector('.vapp-row.is-grid.is-wide.is-compact .vapp-poster.is-wide')).not.toBeNull();
  });

  it('home videos look like Photos: month headings with a count, wide tiles called by their date', async () => {
    answers['/api/videos/section?kind=home'] = {
      kind: 'home',
      items: [
        {
          path: '/p/VID_20241012_101500.mp4',
          name: 'VID_20241012_101500.mp4',
          kind: 'home',
          month: '2024-10',
          taken: '2024-10-12T10:15',
          auto_name: true,
          progress: { position: 30, duration: 150 },
        },
        {
          path: '/p/Birthday cake.mp4',
          name: 'Birthday cake.mp4',
          kind: 'home',
          month: '2024-10',
          taken: '2024-10-03',
          auto_name: false,
        },
        { path: '/p/clip.mp4', name: 'clip.mp4', kind: 'home', month: '' },
      ],
    };
    await h.section('clips');
    await shown(host);
    const heads = [...host.body.querySelectorAll('.vapp-h.is-month')].map((h2) => h2.textContent);
    expect(heads).toEqual(['October 2024 · 2 videos', 'No date · 1 video']);
    expect(host.body.querySelectorAll('.vapp-row.is-grid.is-wide').length).toBe(2);
    expect(host.body.querySelector('.vapp-poster:not(.is-wide)')).toBeNull();
    const tiles = [...host.body.querySelectorAll('.vapp-card')];
    const text = (c, sel) => c.querySelector(sel)?.textContent;
    expect(text(tiles[0], '.vapp-name')).toBe('October 12, 2024');
    expect(text(tiles[0], '.vapp-sub')).toBe('10:15 AM · 2 min left');
    expect(text(tiles[1], '.vapp-name')).toBe('Birthday cake'); // a title a person gave stays
    expect(text(tiles[1], '.vapp-sub')).toBe('October 3, 2024');
    expect(text(tiles[2], '.vapp-name')).toBe('clip');
    expect(host.body.querySelector('.vapp-total')?.textContent).toBe('Home videos: 3');
    expect(homeMod.cardTitle({ kind: 'home', name: 'VID_1.mp4', auto_name: true, taken: '' })).toBe('VID_1');
  });
});

describe('the phone layout', () => {
  const css = readFileSync(resolve(__dirname, '../styles/videos-lazy.css'), 'utf8');
  const rule = (sel, text = css) => {
    const m = text.match(new RegExp(`(^|\\n)\\s*${sel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')} \\{([^}]*)\\}`));
    return m ? m[2] : '';
  };

  it('the ⋯ menu uses a solid opaque surface across dark, light and OLED themes', () => {
    const sheet = rule('.vapp-menu-sheet');
    expect(sheet).toContain('background: var(--card)');
    expect(sheet).toContain('backdrop-filter: none');
    expect(sheet).not.toContain('--kb-surface');
    expect(sheet).not.toContain('--kb-menu-surface');
    expect(rule('body.theme-light .vapp-menu-sheet')).toContain('background: var(--role-n0)');
    expect(rule('body.theme-oled:not(.theme-light) .vapp-menu-sheet')).toContain('background: var(--c-bg)');
  });

  it('a minimised window comes back: no display rule hides it', () => {
    expect(rule('.videos-window')).not.toMatch(/display\s*:\s*none/);
    expect(rule('.videos-window')).toContain('flex-direction: column');
  });

  it('only the content scrolls, inside the window; the bar and tabs keep their size', () => {
    const body = rule('.vapp-body');
    expect(body).toContain('min-height: 0');
    expect(body).toContain('overflow-y: auto');
    expect(body).toContain('overscroll-behavior: contain');
    expect(rule('.vapp-top')).toContain('flex: 0 0 auto');
    const phone = css.slice(css.indexOf('@media (max-width: 768px)'));
    expect(phone.length).toBeGreaterThan(100);
    expect(phone).toMatch(/\.vapp-tabs \{[^}]*scroll-snap-type: x proximity/);
    expect(phone).toMatch(/\.vapp-tab \{[^}]*min-height: 44px/);
    expect(phone).toMatch(/\.vapp-more \{[^}]*width: 44px; height: 44px/);
    expect(phone).toMatch(/\.vapp-menu \{[^}]*bottom: 0/);
    expect(phone).toMatch(/\.vapp-az \{ display: none; \}/);
  });

  it('one header row; on a phone the name big with round buttons and pill tabs, and no title strip above it', () => {
    expect(rule('.vapp-back[hidden] + .vapp-heading')).toContain('clip-path: inset(50%)'); // still read out
    expect(rule('.vapp-search')).toContain('border-radius: 999px');
    expect(rule('.vapp-find-ic')).toContain('position: absolute');
    expect(rule('.vapp-find-btn, .vapp-top-status')).toContain('display: none');
    expect(rule('.videos-window')).toContain('container: vwin / inline-size');
    const narrow = css.slice(css.indexOf('@container vwin (max-width: 519px)'));
    const block = narrow.slice(0, narrow.indexOf('\n}'));
    expect(block).toMatch(/\.vapp-heading \{[^}]*font-size: var\(--kb-fs-display\)/);
    expect(block).toMatch(/\.vapp-find-btn \{ display: inline-flex;/);
    expect(block).toMatch(/\.vapp-find\.is-open \{ display: flex; \}/);
    expect(block).toMatch(/\.vapp-ibtn, \.vapp-top-status \.vapp-status-btn \{ width: 44px; height: 44px;/);
    expect(block).toMatch(/\.vapp-body \.vapp-status \{ display: none; \}/);
    expect(rule('.vapp-poster.is-tall-art .vapp-tcard')).toContain('display: none');
    expect(rule('.vapp-img-fill')).toContain('filter: blur(16px)');
  });

  it("Home follows the window's width, not the screen's: a narrow window drops the banner and shows the library button", () => {
    expect(rule('.vapp-body')).toContain('container: vapp / size');
    const narrow = css.slice(css.indexOf('@container vapp (max-width: 519px)'));
    const block = narrow.slice(0, narrow.indexOf('\n}'));
    expect(block).toMatch(/\.vapp-spot \{ flex-direction: column;/); // a card with the art on top (VideosPhone)
    expect(block).toMatch(/\.vapp-row\.is-wide \{ --vapp-tile: 72cqw; \}/);
    expect(block).toMatch(/\.vapp-status-line \{ display: none; \}/);
    expect(block).toMatch(/\.vapp-status-btn \{ display: inline-flex; \}/);
    expect(rule('.vapp-spot')).toContain('height: min(240px, 40cqh)');
    expect(rule('.vapp-status-btn')).toContain('min-height: 44px');
    // rows scroll on their own; the old phone grid column is gone
    expect(rule('.vapp-row')).toContain('overflow-x: auto');
    expect(css).not.toContain('grid-auto-columns: 128px');
  });

  it('text on pictures sits on the always-dark scrim, never on a theme shade, and no colour is typed in', () => {
    for (const sel of ['.vapp-more', '.vapp-arrow', '.vapp-spot', '.vapp-spot-btn']) {
      expect(rule(sel)).toContain('rgb(var(--kb-on-scrim-rgb))');
      expect(rule(sel)).not.toContain('--kb-shade-40');
    }
    expect(rule('.vapp-bar')).toContain('rgba(var(--kb-scrim-rgb), 0.6)');
    expect(rule('.vapp-new')).toContain('background: var(--kb-badge-new)');
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b/i);
    expect(css).not.toContain('!important');
    const tokens = readFileSync(resolve(__dirname, '../styles/00-tokens.css'), 'utf8');
    expect(tokens).toMatch(/--kb-scrim-rgb: 7, 14, 16;/);
    expect(tokens).toMatch(/--kb-on-scrim-rgb: 242, 247, 247;/);
  });

  it('the detail and show pages follow the window: poster above the title under 520 px, a shorter header under 420 px high', () => {
    const block = (q) => {
      const at = css.indexOf(q);
      const rest = css.slice(at);
      return at < 0 ? '' : rest.slice(0, rest.indexOf('\n}'));
    };
    const narrow = [...css.matchAll(/@container vapp \(max-width: 519px\) \{([\s\S]*?)\n\}/g)]
      .map((m) => m[1])
      .join('');
    expect(narrow).toMatch(/\.vapp-hero \{ flex-direction: column;/);
    expect(narrow).toMatch(/\.vapp-poster\.is-hero \{[^}]*width: 120px/);
    expect(narrow).toMatch(/\.vapp-poster\.is-ep \{[^}]*width: 112px/);
    const short = [...css.matchAll(/@container vapp \(max-height: 420px\) \{([\s\S]*?)\n\}/g)]
      .map((m) => m[1])
      .join('');
    expect(short).toMatch(/\.vapp-head\.has-art \{[^}]*padding-top: 12px/);
    expect(short).toMatch(/\.vapp-poster\.is-hero \{[^}]*width: 96px/);
    expect(block('@media (max-width: 768px)')).not.toMatch(/\.vapp-hero \{/); // the window decides, not the screen
    // words on the backdrop sit on the always-dark scrim, in every theme
    expect(rule('.vapp-head.has-art')).toContain('background: rgb(var(--kb-scrim-rgb))');
    expect(rule('.vapp-head.has-art')).toContain('color: rgb(var(--kb-on-scrim-rgb))');
    expect(rule('.vapp-backdrop::after')).toContain('rgba(var(--kb-scrim-rgb), 0.7) 100%');
    expect(rule('.vapp-unseen')).toContain('rgba(var(--kb-scrim-rgb), 0.75)');
    expect(rule('.vapp-poster.is-spoiler .vapp-img')).toContain('filter: blur(');
    expect(css).not.toContain('.vapp-banner');
  });

  it('no Videos code scrolls the page (no scrollIntoView)', () => {
    for (const f of [
      'videos-home.js',
      'videos-sections.js',
      'videos-show.js',
      'videos-detail.js',
      'videos-library.js',
      'videos-settings.js',
      'videos-actions.js',
      'videos-tiles.js',
      'videos-rows.js',
      'videos-meta.js',
    ]) {
      expect(readFileSync(resolve(__dirname, '../components/videos', f), 'utf8')).not.toContain('scrollIntoView(');
    }
  });

  it('a new view starts at its top; Back returns to where the list was', async () => {
    answers['/api/videos/section?kind=films'] = { kind: 'films', items: [film('Amber'), film('Birch')] };
    answers[`/api/videos/item?path=${encodeURIComponent(film('Birch').path)}`] = {
      item: film('Birch'),
      folder: FILMS,
      lists: [],
      asleep: true,
      details: {},
    };
    answers['/api/videos/lists'] = { lists: [] };
    await h.section('films');
    await shown(host);
    host.body.scrollTop = 120;
    click(host, `[data-vapp-detail="${film('Birch').path}"]`);
    await vi.waitFor(() => expect(h.view).toBe('detail'));
    await shown(host);
    expect(host.body.scrollTop).toBe(0);
    host.back.click();
    await vi.waitFor(() => expect(h.view).toBe('films'));
    await shown(host);
    expect(host.body.scrollTop).toBe(120);
  });
});

describe("the player's settings follow the person", () => {
  const storage = () => {
    const store = new Map();
    return { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) };
  };

  it("the account's copy wins over this browser's and is sent after a change", async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const user = { id: 'u1', preferences: { player: { subSize: 'xl', speed: 1.5, volume: null } } };
    /** @type {any} */ (globalThis).kibotoUser = user;
    const s = storage();
    s.setItem('kiboto_player:u1', JSON.stringify({ subSize: 's', volume: 0.4 }));
    const p = prefs.loadPrefs(s);
    expect(p.subSize).toBe('xl');
    expect(p.speed).toBe(1.5);
    expect(p.volume).toBe(0.4);
    prefs.savePrefs({ volume: 0.7 }, s);
    prefs.savePrefs({ audioLang: 'ger', subsByAudio: { ger: 'eng', 'a-very-long-language-name': 'x' } }, s);
    expect(user.preferences.player.volume).toBe(0.7);
    expect(calls.filter((c) => c[0] === 'PUT')).toEqual([]);
    await vi.advanceTimersByTimeAsync(prefs.SEND_DELAY_MS);
    const sent = calls.filter((c) => c[0] === 'PUT');
    expect(sent.length).toBe(1);
    expect(sent[0][2].player).toMatchObject({
      volume: 0.7,
      audioLang: 'ger',
      subSize: 'xl',
      speed: 1.5,
      subsByAudio: { ger: 'eng' },
    });
    // the per-file timing stays here
    prefs.savePrefs({ sync: { '/a.mkv': 1 } }, s);
    await vi.advanceTimersByTimeAsync(prefs.SEND_DELAY_MS);
    expect(calls.filter((c) => c[0] === 'PUT').length).toBe(1);
    // someone else's settings (an explicit user that is not signed in) are never sent
    prefs.savePrefs({ volume: 0.2 }, s, { id: 'u2' });
    await vi.advanceTimersByTimeAsync(prefs.SEND_DELAY_MS);
    expect(calls.filter((c) => c[0] === 'PUT').length).toBe(1);
    expect(
      prefs.forAccount({
        subSize: 'huge',
        audioLang: 'not a language',
        quality: '4k',
        speed: 9,
        volume: 3,
        subStyle: 'bold',
        autoSkip: 'yes',
      })
    ).toMatchObject({
      subSize: null,
      audioLang: null,
      quality: null,
      speed: 4,
      volume: 1,
      subStyle: null,
      autoSkip: true,
    });
    expect(prefs.forAccount({ subStyle: 'mine' })).toMatchObject({ subStyle: 'mine', autoSkip: false });
    expect(prefs.accountPrefs(null)).toEqual({});
  });
});
