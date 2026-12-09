// Video settings (videos-settings.js): the Settings button with its gear, the page title, the content
// tabs hidden while it shows, the sections each role sees (household apart from the person's own),
// the rows that open other places, the "On this page" jumps and Folders read again without losing
// what is typed elsewhere.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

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
      return {};
    },
    put: async (url, body) => {
      calls.push(['PUT', url, body]);
      return {};
    },
    delete: async (url) => {
      calls.push(['DELETE', url]);
      return {};
    },
  },
}));
vi.mock('../components/dock.js', () => ({ makeDraggable: vi.fn(), bringToFront: vi.fn() }));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showDangerConfirm: (_title, _msg, ok) => ok(),
  showPromptToast: vi.fn(),
}));

const app = await import('../components/videos/videos-app.js');
const set = await import('../components/videos/videos-settings.js');
const prefs = await import('../components/player/prefs.js');

const FOLDER = {
  path: '/mnt/user/media/Films',
  name: 'Films',
  count: 3,
  state: 'ok',
  last_read: 1_700_000_000,
  errors: 0,
  kind: 'auto',
};
const lib = (over = {}) => ({
  folders: [FOLDER],
  excluded: ['/mnt/user/junk'],
  reading: { active: false, files: 0, waiting: 0, folder: '' },
  why: '',
  can_manage: true,
  can_set_online: true,
  can_set_limits: true,
  adult: true,
  my_limit: null,
  ...over,
});
const ONLINE = {
  tmdb: { key_set: false, fetch: false, tvmaze: false, country: 'US' },
  opensubtitles: { key_set: false },
  countries: ['US', 'GB'],
  status: null,
};
const RATINGS = {
  people: [{ username: 'robin', display_name: 'Robin', limit: null }],
  choices: { US: [{ rating: 'PG-13', age: 13 }] },
  details_on: true,
};
const ADMIN = { lib: lib(), online: ONLINE, ratings: RATINGS };

function render(d) {
  const body = document.createElement('div');
  body.innerHTML = String(set.settingsHtml(d));
  document.body.append(body);
  return body;
}
const ids = (body, sel) => [...body.querySelectorAll(sel)].map((el) => /** @type {HTMLElement} */ (el).dataset.vsetSec);

beforeEach(() => {
  calls.length = 0;
  answers = {};
  document.body.innerHTML = '';
  /** @type {any} */ (window).DockManager = {
    windows: {},
    register: vi.fn(),
    restore: vi.fn(),
    minimize: vi.fn(),
    unregister: vi.fn(),
  };
});
afterEach(() => {
  app.closeAllVideos();
  delete (/** @type {any} */ (window).DockManager);
  delete (/** @type {any} */ (window).openManagementSection);
});

describe('the Settings button and the page around it', () => {
  it('is called Settings with the gear, opens "Video settings" and hides the tabs until Back', async () => {
    answers['/api/videos/home'] = {
      up_next: [],
      new_films: [],
      counts: { films: 1, shows: 1, home: 1 },
      indexed: true,
    };
    answers['/api/videos/library'] = lib({ can_set_online: false, can_set_limits: false });
    const win = app.openVideosApp();
    const btn = /** @type {HTMLElement} */ (win.querySelector('[data-vapp-settings]'));
    expect(btn.textContent?.trim()).toBe('Settings');
    expect(btn.getAttribute('aria-label')).toBe('Video settings');
    expect(btn.querySelector('use')?.getAttribute('href')).toBe('/zi-sprite.svg#zi-settings');
    expect(win.querySelector('[data-vapp-library]')).toBeNull();
    const tabs = /** @type {HTMLElement} */ (win.querySelector('[data-vapp-tabs]'));
    const search = /** @type {HTMLElement} */ (win.querySelector('.vapp-search'));
    const back = /** @type {HTMLElement} */ (win.querySelector('[data-vapp-back]'));
    await vi.waitFor(() => expect(win.querySelector('[data-vapp-body]')?.getAttribute('aria-busy')).toBe('false'));

    btn.click();
    await vi.waitFor(() => expect(win.querySelector('[data-vset-sec="folders"]')).not.toBeNull());
    expect(win.querySelector('.vapp-heading')?.textContent).toBe('Video settings');
    expect(btn.getAttribute('aria-pressed')).toBe('true');
    expect(tabs.hidden).toBe(true);
    expect(search.hidden).toBe(true);
    expect(back.hidden).toBe(false);
    expect(back.textContent).toBe('Back to videos');

    back.click();
    await vi.waitFor(() => expect(win.querySelector('.vapp-heading')?.textContent).toBe('Videos'));
    expect(tabs.hidden).toBe(false);
    expect(search.hidden).toBe(false);
    expect(back.textContent).toBe('Back');
    expect(btn.getAttribute('aria-pressed')).toBe('false');
    expect(tabs.querySelector('[aria-current="page"]')?.getAttribute('data-vapp-tab')).toBe('home');
  });
});

describe('what each person sees', () => {
  it('an administrator: household sections in order, then For you, then Privacy', () => {
    const body = render(ADMIN);
    expect(ids(body, '.vset-group.is-house [data-vset-sec]')).toEqual(['folders', 'online', 'limits', 'sharing']);
    expect(ids(body, '.vset-group.is-you [data-vset-sec]')).toEqual(['playback', 'browse', 'yours']);
    expect(ids(body, '[data-vset-sec]').at(-1)).toBe('privacy');
    const jumps = [...body.querySelectorAll('[data-vset-jump]')].map(
      (b) => /** @type {HTMLElement} */ (b).dataset.vsetJump
    );
    expect(jumps).toEqual(['folders', 'online', 'limits', 'sharing', 'playback', 'browse', 'yours', 'privacy']);
    expect(body.querySelector('.vset-nav')?.getAttribute('aria-label')).toBe('On this page');
    // every section is named by its heading for screen readers
    for (const sec of body.querySelectorAll('[data-vset-sec]')) {
      expect(body.querySelector(`#${sec.getAttribute('aria-labelledby')}`)?.textContent).toBeTruthy();
    }
    expect(body.querySelector('[data-vonl="tmdb:key"]')).not.toBeNull();
    expect(body.querySelector('[data-vonl-limit="robin"]')).not.toBeNull();
    expect(body.querySelector('[data-vlib-add]')).not.toBeNull();
    // the administrator's own row: their own keys; Watch together sits under Sharing for them
    expect(body.querySelector('.is-you [data-vset-row="accounts"]')).not.toBeNull();
    expect(body.querySelector('.is-house [data-vset-row="together"]')).not.toBeNull();
    expect(body.querySelector('.is-you [data-vset-row="together"]')).toBeNull();
    expect(body.textContent).toContain('Household settings apply to everyone');
  });

  it('a household member sees the folders they may open and only their own settings', () => {
    const body = render({
      lib: lib({ can_manage: false, can_set_online: false, can_set_limits: false }),
      online: null,
      ratings: null,
    });
    expect(ids(body, '.is-house [data-vset-sec]')).toEqual(['folders']);
    expect(body.querySelector('[data-vlib-readonly]')).not.toBeNull();
    expect(body.querySelector('[data-vlib-add],[data-vonl],[data-vonl-limit],[data-vset-place="kib"]')).toBeNull();
    expect(body.querySelector('[data-vset-row="dlna"],[data-vset-row="cast"]')).toBeNull();
    expect(body.querySelector('.is-you [data-vset-row="accounts"]')).not.toBeNull();
    expect(body.querySelector('.is-you [data-vset-row="together"]')).not.toBeNull();
    expect(body.querySelector('[data-vset-limit]')).toBeNull();
    expect(body.textContent).toContain('Set by whoever runs this NAS');
  });

  it('a kid with a limit sees it, and no own keys or Watch together', () => {
    const body = render({
      lib: lib({
        can_manage: false,
        can_set_online: false,
        can_set_limits: false,
        adult: false,
        my_limit: { country: 'US', max_age: 13, rating: 'PG-13', unrated: false },
      }),
      online: null,
      ratings: null,
    });
    expect(body.querySelector('[data-vset-limit]')?.textContent).toContain('Up to PG-13 (United States)');
    expect(body.querySelector('[data-vset-limit]')?.textContent).toContain('Videos without a rating are hidden.');
    expect(body.querySelector('[data-vset-row="accounts"],[data-vset-row="together"]')).toBeNull();
    expect(set.ownLimitText({ country: 'GB', max_age: 12, unrated: true })).toBe(
      'Up to 12+ (United Kingdom). Videos without a rating show too.'
    );
    expect(set.ownLimitText(null)).toBe('');
  });

  it('a guest sees the folders, their own playback choices and Privacy', () => {
    const body = render({
      lib: lib({ can_manage: false, can_set_online: false, can_set_limits: false, adult: false }),
      online: null,
      ratings: null,
    });
    expect(ids(body, '[data-vset-sec]')).toEqual(['folders', 'playback', 'browse', 'privacy']);
  });

  it('someone who sets age limits but not the online keys', () => {
    const body = render({ lib: lib({ can_set_online: false }), online: null, ratings: RATINGS });
    expect(ids(body, '.is-house [data-vset-sec]')).toEqual(['folders', 'limits']);
    expect(body.querySelector('[data-vset-row="family"] [data-vapp-go="home"]')).not.toBeNull();
  });

  it('folders: clear words for what a folder holds, its actions grouped, Never read explained', () => {
    const body = render(ADMIN);
    const kind = /** @type {HTMLSelectElement} */ (body.querySelector('[data-vlib-kind]'));
    expect(kind.closest('label')?.textContent).toContain('What it holds');
    expect([...kind.options].map((o) => o.textContent)).toEqual([
      'Kiboto guesses from the names',
      'Films',
      'TV shows',
      'Home videos',
    ]);
    const group = body.querySelector('.vlib-btns[role="group"]');
    expect(group?.getAttribute('aria-label')).toBe('Actions for Films');
    expect(group?.querySelector('[data-vlib-read]')?.getAttribute('aria-label')).toBe('Read Films again');
    expect(body.querySelector('.vlib-more')?.textContent).toContain(
      'so no video in them shows in Videos, Photos or search'
    );
  });
});

describe('rows that open other places', () => {
  it('each button opens its place in Settings; nothing breaks when Settings is not there', () => {
    const body = render(ADMIN);
    const open = vi.fn();
    /** @type {any} */ (window).openManagementSection = open;
    const bound = set.bindSettings({ body, get: vi.fn(), data: ADMIN, reload: vi.fn() });
    for (const name of ['kib', 'dlna', 'cast', 'account']) {
      /** @type {HTMLElement} */ (body.querySelector(`[data-vset-place="${name}"]`)).click();
    }
    expect(open.mock.calls).toEqual([
      ['mgmt-sec-ai', 'mgmt-pane-ai-index'],
      ['mgmt-sec-network', 'dlna-card'],
      ['mgmt-sec-network', 'cast-card'],
      ['mgmt-sec-system-group', 'account-media-mount'],
    ]);
    delete (/** @type {any} */ (window).openManagementSection);
    expect(set.openPlace('dlna')).toBe(false);
    expect(set.openPlace('nowhere', { openManagementSection: open })).toBe(false);
    bound.destroy();
  });

  it('"On this page" moves to a section inside the window and focuses it', () => {
    const body = render(ADMIN);
    const bound = set.bindSettings({ body, get: vi.fn(), data: ADMIN, reload: vi.fn() });
    /** @type {HTMLElement} */ (body.querySelector('[data-vset-jump="privacy"]')).click();
    expect(document.activeElement).toBe(body.querySelector('[data-vset-sec="privacy"]'));
    expect(set.jumpToSection(body, 'nowhere')).toBe(false);
    bound.destroy();
  });
});

describe('loading and reading again', () => {
  it('asks for the online parts only when the person may set them', async () => {
    answers['/api/videos/library'] = lib({ can_set_online: false, can_set_limits: false });
    const asked = [];
    const own = await set.loadSettings((u) => (asked.push(u), answer(u)));
    expect(own.online).toBeNull();
    expect(asked).toEqual(['/api/videos/library']);
    answers['/api/videos/library'] = lib();
    answers['/api/videos/online'] = ONLINE;
    answers['/api/videos/ratings'] = RATINGS;
    const all = await set.loadSettings((u) => answer(u));
    expect(all.online).toEqual(ONLINE);
    expect(all.ratings).toEqual(RATINGS);
    expect((await set.loadSettings(async () => null)).lib).toEqual({});
  });

  it('while Kib reads, only Folders is read again: a key being typed stays, focus comes back', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const reading = lib({ reading: { active: true, files: 5, waiting: 0, folder: 'Films' } });
    const d = { ...ADMIN, lib: reading };
    const body = render(d);
    let n = 0;
    const get = vi.fn(async () => (n++ ? lib() : reading));
    const reload = vi.fn();
    const bound = set.bindSettings({ body, get, data: d, reload });
    const key = /** @type {HTMLInputElement} */ (body.querySelector('[data-vonl="tmdb:key"]'));
    key.value = 'half-typed';
    /** @type {HTMLElement} */ (body.querySelector('[data-vlib-kind]')).focus();
    await vi.advanceTimersByTimeAsync(4000);
    expect(get).toHaveBeenCalledWith('/api/videos/library');
    expect(body.querySelector('[data-vonl="tmdb:key"]')).toBe(key);
    expect(key.value).toBe('half-typed');
    expect(document.activeElement?.matches('[data-vlib-kind]')).toBe(true);
    await vi.advanceTimersByTimeAsync(4000); // asks again while reading
    expect(body.querySelector('[data-vlib-status]')?.textContent).toBe('Kib is not reading anything now.');
    await vi.advanceTimersByTimeAsync(8000); // and stops once it has finished
    expect(get).toHaveBeenCalledTimes(2);
    expect(reload).not.toHaveBeenCalled();
    bound.destroy();
  });

  it('a failed read leaves the section as it was', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const reading = lib({ reading: { active: true, files: 5, waiting: 0, folder: 'Films' } });
    const body = render({ ...ADMIN, lib: reading });
    const get = vi.fn(async () => {
      throw new Error('offline');
    });
    const bound = set.bindSettings({ body, get, data: { ...ADMIN, lib: reading }, reload: vi.fn() });
    await vi.advanceTimersByTimeAsync(4000);
    expect(body.querySelector('[data-vlib-status]')?.textContent).toContain('Reading Films');
    bound.destroy();
  });
});

describe('playback and subtitles, for each person', () => {
  afterEach(() => {
    delete (/** @type {any} */ (globalThis).kibotoUser);
    localStorage.clear();
  });

  it("shows the person's player choices and keeps a change with their account", async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const user = { id: 7, preferences: { player: { subSize: 'l', subBg: 'box', quality: '720', surround: true } } };
    /** @type {any} */ (globalThis).kibotoUser = user;
    const d = {
      lib: lib({ can_manage: false, can_set_online: false, can_set_limits: false }),
      online: null,
      ratings: null,
    };
    const body = render(d);
    const sel = (name) => /** @type {HTMLSelectElement} */ (body.querySelector(`[data-vset-pref="${name}"]`));
    expect(sel('subSize').value).toBe('l');
    expect(sel('subBg').value).toBe('box');
    expect(sel('subPos').value).toBe('bottom');
    expect(sel('quality').value).toBe('720');
    expect([...sel('quality').options].map((o) => o.textContent)).toEqual([
      'Automatic',
      'Original',
      '1080p',
      '720p',
      'Phone (small)',
    ]);
    const box = /** @type {HTMLInputElement} */ (body.querySelector('[data-vset-pref="surround"]'));
    expect(box.checked).toBe(true);
    expect(sel('subSize').closest('label')?.textContent).toContain('Subtitle size');

    const bound = set.bindSettings({ body, get: vi.fn(), data: d, reload: vi.fn() });
    sel('quality').value = 'auto';
    sel('quality').dispatchEvent(new Event('change', { bubbles: true }));
    sel('subPos').value = 'top';
    sel('subPos').dispatchEvent(new Event('change', { bubbles: true }));
    box.checked = false;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    expect(body.querySelector('[data-vset-pref-said]')?.textContent).toBe('Saved.');
    const now = prefs.loadPrefs();
    expect([now.quality, now.subPos, now.surround, now.subSize]).toEqual([null, 'top', false, 'l']);
    await vi.advanceTimersByTimeAsync(prefs.SEND_DELAY_MS);
    const sent = calls.filter((c) => c[0] === 'PUT' && c[1] === '/api/auth/me/preferences');
    expect(sent.length).toBe(1);
    expect(sent[0][2].player).toMatchObject({ quality: null, subPos: 'top', surround: false, subSize: 'l' });
    bound.destroy();
  });

  it('Hide spoilers is off unless the person turned it on, and a change goes to their Videos view', () => {
    const d = { lib: lib({ can_manage: false }), online: null, ratings: null };
    const box = (body) => /** @type {HTMLInputElement} */ (body.querySelector('[data-vset-view="spoilers"]'));
    expect(box(render(d)).checked).toBe(false);
    const body = render({ ...d, view: { spoilers: true } });
    expect(box(body).checked).toBe(true);
    expect(box(body).closest('label')?.textContent).toContain('Hide spoilers');
    const onView = vi.fn();
    const bound = set.bindSettings({ body, get: vi.fn(), data: d, reload: vi.fn(), onView });
    box(body).checked = false;
    box(body).dispatchEvent(new Event('change', { bubbles: true }));
    expect(onView).toHaveBeenCalledWith({ spoilers: false });
    expect(body.querySelector('[data-vset-view-said]')?.textContent).toBe('Saved.');
    bound.destroy();
  });

  it('savePref turns each control into the choice the player keeps', () => {
    const save = vi.fn((x) => x);
    const el = (name, value, checked = false) => /** @type {any} */ ({ dataset: { vsetPref: name }, value, checked });
    expect(set.savePref(el('quality', 'phone'), save)).toEqual({ quality: 'phone' });
    expect(set.savePref(el('quality', 'auto'), save)).toEqual({ quality: null });
    expect(set.savePref(el('surround', '', true), save)).toEqual({ surround: true });
    expect(set.savePref(el('subBg', 'none'), save)).toEqual({ subBg: 'none' });
  });
});
