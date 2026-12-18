// Video settings (videos-settings.js, the VideosSettings board): the Settings button with its gear, the
// page's own header, the cards each role sees (For me apart from Household), the links to other places,
// For me | Household, Find a setting, and Folders read again without losing what is typed elsewhere.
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
vi.mock('../components/dock.js', () => ({
  makeDraggable: vi.fn(),
  bringToFront: vi.fn(),
  toggleWindowMaximize: vi.fn(),
}));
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
  it('is a gear named Video settings, opens "Video settings" and hides the tabs until Back', async () => {
    answers['/api/videos/home'] = {
      up_next: [],
      new_films: [],
      counts: { films: 1, shows: 1, home: 1 },
      indexed: true,
    };
    answers['/api/videos/library'] = lib({ can_set_online: false, can_set_limits: false });
    const win = app.openVideosApp();
    const btn = /** @type {HTMLElement} */ (win.querySelector('[data-vapp-settings]'));
    expect(btn.textContent?.trim()).toBe(''); // the Main board's gear, one header row
    expect(btn.getAttribute('aria-label')).toBe('Cinema settings');
    expect(btn.querySelector('use')?.getAttribute('href')).toBe('/zi-sprite.svg#zi-settings');
    expect(win.querySelector('[data-vapp-library]')).toBeNull();
    const tabs = /** @type {HTMLElement} */ (win.querySelector('[data-vapp-tabs]'));
    const search = /** @type {HTMLElement} */ (win.querySelector('[data-vapp-find]'));
    const back = /** @type {HTMLElement} */ (win.querySelector('[data-vapp-back]'));
    await vi.waitFor(() => expect(win.querySelector('[data-vapp-body]')?.getAttribute('aria-busy')).toBe('false'));

    btn.click();
    await vi.waitFor(() => expect(win.querySelector('[data-vset-sec="folders"]')).not.toBeNull());
    expect(win.querySelector('.vapp-heading')?.textContent).toBe('Cinema settings');
    expect(win.classList.contains('is-vset')).toBe(true); // the page draws its own header
    expect(btn.getAttribute('aria-pressed')).toBe('true');
    expect(tabs.hidden).toBe(true);
    expect(search.hidden).toBe(true);
    expect(back.hidden).toBe(false);
    expect(back.textContent).toBe('Back to videos');

    /** @type {HTMLElement} */ (win.querySelector('[data-vset-back]')).click(); // the page's own Back
    await vi.waitFor(() => expect(win.querySelector('.vapp-heading')?.textContent).toBe('Cinema'));
    expect(win.classList.contains('is-vset')).toBe(false);
    expect(tabs.hidden).toBe(false);
    expect(search.hidden).toBe(false);
    expect(back.textContent).toBe('Back');
    expect(btn.getAttribute('aria-pressed')).toBe('false');
    expect(tabs.querySelector('[aria-current="page"]')?.getAttribute('data-vapp-tab')).toBe('home');
  });
});

describe('what each person sees', () => {
  it('an administrator: For me cards, then the Household cards in their columns', () => {
    const body = render(ADMIN);
    expect(ids(body, '.vset-part.is-me [data-vset-sec]')).toEqual(['subtitles', 'playback', 'browse', 'yours']);
    expect(ids(body, '.vset-part.is-house .vset-card')).toEqual(['folders', 'online', 'limits', 'sharing']);
    // cards of one column stack: Age limits and Sharing at home share the fourth column
    const cols = [...body.querySelectorAll('.is-house .vset-col')].map((c) => ids(c, '.vset-card'));
    expect(cols).toEqual([['folders'], ['online'], ['limits', 'sharing']]);
    // every card is named by its heading for screen readers
    for (const sec of body.querySelectorAll('.vset-card')) {
      expect(body.querySelector(`#${sec.getAttribute('aria-labelledby')}`)?.textContent).toBeTruthy();
    }
    expect(body.querySelector('[data-vonl="tmdb:key"]')).not.toBeNull();
    expect(body.querySelector('[data-vonl-limit="robin"]')).not.toBeNull();
    expect(body.querySelector('[data-vlib-add]')).not.toBeNull();
    // their own keys under For me; Watch together, DLNA and casting under Sharing at home
    expect(body.querySelector('.is-me #vset-own[data-vset-own-online]')?.hasAttribute('hidden')).toBe(true);
    expect(body.querySelector('.is-house [data-vset-place="dlna"]')).not.toBeNull();
    expect(body.querySelector('[data-vset-sec="sharing"]')?.textContent).toContain('Watch together');
    expect(body.querySelector('#vset-house-h')?.nextElementSibling?.textContent).toBe(
      'Applies to everyone. Only administrators can change these.'
    );
  });

  it('the header: Back, Settings, For me | Household, saves at once, the library in a pill, Find', () => {
    const body = render(ADMIN);
    const head = /** @type {HTMLElement} */ (body.querySelector('.vset-head'));
    expect(head.querySelector('[data-vset-back]')?.getAttribute('aria-label')).toBe('Back to videos');
    expect(head.querySelector('.vset-title')?.textContent).toBe('Settings');
    expect(
      [...head.querySelectorAll('[data-vset-part]')].map((b) => [b.textContent, b.getAttribute('aria-pressed')])
    ).toEqual([
      ['For me', 'true'],
      ['Household', 'false'],
    ]);
    expect(head.textContent).toContain('Changes save at once');
    expect(head.querySelector('[data-vset-pill]')?.textContent).toBe('1 folder · 3 videos');
    const many = lib({ folders: [FOLDER, { ...FOLDER, path: '/b', name: 'B', count: 1237 }] });
    expect(set.pillText(many)).toBe('2 folders · 1,240 videos');
    expect(set.pillText(lib({ reading: { active: true, files: 9, waiting: 0, folder: 'Films' } }))).toBe(
      'Reading Films… Files read so far: 9.'
    );
    expect(head.querySelector('[data-vset-find]')?.getAttribute('aria-label')).toBe('Find a setting');
  });

  it('a household member sees the folders they may open and only their own settings', () => {
    const body = render({
      lib: lib({ can_manage: false, can_set_online: false, can_set_limits: false }),
      online: null,
      ratings: null,
    });
    expect(ids(body, '.is-house .vset-card')).toEqual(['folders', 'sharing']);
    expect(body.querySelector('[data-vlib-readonly]')).not.toBeNull();
    expect(body.querySelector('[data-vlib-add],[data-vlib-more],[data-vonl],[data-vonl-limit]')).toBeNull();
    expect(body.querySelector('[data-vset-place]')).toBeNull(); // Watch together only, no DLNA or casting
    expect(body.querySelector('[data-vset-sec="sharing"]')?.textContent).toContain('Watch together');
    expect(body.querySelector('.is-me [data-vset-own-online]')).not.toBeNull();
    expect(body.querySelector('[data-vset-limit]')?.textContent).toBe('No limit');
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
    expect(body.querySelector('[data-vset-limit]')?.textContent).toBe('Up to PG-13');
    const yours = body.querySelector('[data-vset-sec="yours"]')?.textContent;
    expect(yours).toContain('Up to PG-13 (United States). Videos without a rating are hidden.');
    expect(yours).toContain('An administrator set it');
    expect(body.querySelector('[data-vset-own-online],[data-vset-sec="sharing"]')).toBeNull();
    expect(set.ownLimitText({ country: 'GB', max_age: 12, unrated: true })).toBe(
      'Up to 12+ (United Kingdom). Videos without a rating show too.'
    );
    expect(set.ownLimitText(null)).toBe('');
  });

  it('a guest sees the folders and their own choices', () => {
    const body = render({
      lib: lib({ can_manage: false, can_set_online: false, can_set_limits: false, adult: false }),
      online: null,
      ratings: null,
    });
    expect(ids(body, '.vset-card')).toEqual(['subtitles', 'playback', 'browse', 'yours', 'folders']);
  });

  it('someone who sets age limits but not the online keys', () => {
    const body = render({ lib: lib({ can_set_online: false }), online: null, ratings: RATINGS });
    expect(ids(body, '.is-house .vset-card')).toEqual(['folders', 'limits', 'sharing']);
    expect(body.querySelector('[data-vset-sec="limits"] [data-vapp-go="home"]')?.textContent).toContain(
      'Family lists: made from Home'
    );
  });

  it('folders: state, what each holds, ⋯ for managers, Never read explained', () => {
    const body = render(ADMIN);
    const row = /** @type {HTMLElement} */ (body.querySelector('[data-vlib-folder]'));
    expect(row.querySelector('.vlib-state')?.textContent).toBe('Up to date · 3 videos');
    expect(row.querySelector('.vlib-holds')?.textContent).toBe('Holds: Kiboto guesses');
    expect(row.querySelector('[data-vlib-more]')?.getAttribute('aria-label')).toBe('Actions for Films');
    expect(body.querySelector('.vlib-more')?.textContent).toContain(
      'so no video in them shows in Cinema, Photos or search'
    );
    expect(body.textContent).toContain('Folders are read while their drives are awake.');
  });
});

describe('links, parts and Find a setting', () => {
  it('each link opens its place in Settings; nothing breaks when Settings is not there', () => {
    const body = render({ ...ADMIN, net: { dlna: false, cast: true } });
    expect(body.querySelector('[data-vset-place="dlna"]')?.textContent).toBe('Off · Network›');
    expect(body.querySelector('[data-vset-place="cast"]')?.textContent).toBe('On · Network›');
    const open = vi.fn();
    /** @type {any} */ (window).openManagementSection = open;
    const bound = set.bindSettings({ body, get: vi.fn(), data: ADMIN, reload: vi.fn() });
    for (const name of ['dlna', 'cast']) {
      /** @type {HTMLElement} */ (body.querySelector(`[data-vset-place="${name}"]`)).click();
    }
    expect(open.mock.calls).toEqual([
      ['mgmt-sec-network', 'dlna-card'],
      ['mgmt-sec-network', 'cast-card'],
    ]);
    delete (/** @type {any} */ (window).openManagementSection);
    expect(set.openPlace('dlna')).toBe(false);
    expect(set.openPlace('nowhere', { openManagementSection: open })).toBe(false);
    // unknown states (the NAS did not say) leave only the link
    expect(render(ADMIN).querySelector('[data-vset-place="dlna"]')?.textContent).toBe('Network›');
    bound.destroy();
  });

  it('For me | Household move to their part and mark it; Back goes back; toggles show their part', () => {
    const body = render(ADMIN);
    const back = vi.fn();
    const bound = set.bindSettings({ body, get: vi.fn(), data: ADMIN, reload: vi.fn(), back });
    const house = /** @type {HTMLElement} */ (body.querySelector('[data-vset-part="house"]'));
    house.click();
    expect(document.activeElement).toBe(body.querySelector('#vset-house'));
    expect(house.getAttribute('aria-pressed')).toBe('true');
    expect(body.querySelector('[data-vset-part="me"]')?.getAttribute('aria-pressed')).toBe('false');
    expect(set.jumpToSection(body, 'nowhere')).toBe(false);
    /** @type {HTMLElement} */ (body.querySelector('[data-vset-back]')).click();
    expect(back).toHaveBeenCalledTimes(1);
    const privacy = /** @type {HTMLElement} */ (body.querySelector('[data-vset-toggle="vset-privacy"]'));
    privacy.click();
    expect(body.querySelector('#vset-privacy')?.hasAttribute('hidden')).toBe(false);
    expect(privacy.getAttribute('aria-expanded')).toBe('true');
    expect(body.querySelector('#vset-privacy')?.textContent).toContain('This product uses the TMDB API');
    privacy.click();
    expect(body.querySelector('#vset-privacy')?.hasAttribute('hidden')).toBe(true);
    bound.destroy();
  });

  it('your own keys are drawn the first time Add… opens them', async () => {
    answers['/api/media/online'] = { tmdb: { enabled: false, key_set: false }, opensubtitles: { enabled: false } };
    const body = render(ADMIN);
    const bound = set.bindSettings({ body, get: vi.fn(), data: ADMIN, reload: vi.fn() });
    const add = /** @type {HTMLElement} */ (body.querySelector('[data-vset-toggle="vset-own"]'));
    expect(add.textContent).toBe('Add…');
    add.click();
    await vi.waitFor(() => expect(body.querySelector('#vset-own #media-online-card')).not.toBeNull());
    expect(render({ ...ADMIN, ownKeys: true }).querySelector('[data-vset-toggle="vset-own"]')?.textContent).toBe(
      'Change'
    );
    bound.destroy();
  });

  it('Find a setting steps back the cards whose words do not match', () => {
    const body = render(ADMIN);
    const bound = set.bindSettings({ body, get: vi.fn(), data: ADMIN, reload: vi.fn() });
    const find = /** @type {HTMLInputElement} */ (body.querySelector('[data-vset-find]'));
    find.value = 'surround';
    find.dispatchEvent(new Event('input', { bubbles: true }));
    expect(ids(body, '.vset-card:not(.is-dim)')).toEqual(['playback']);
    find.value = '';
    find.dispatchEvent(new Event('input', { bubbles: true }));
    expect(body.querySelector('.vset-card.is-dim')).toBeNull();
    bound.destroy();
  });
});

describe('loading and reading again', () => {
  it('asks for the online parts only when the person may set them', async () => {
    answers['/api/videos/library'] = lib({ can_set_online: false, can_set_limits: false });
    const asked = [];
    const own = await set.loadSettings((u) => (asked.push(u), answer(u)));
    expect(own.online).toBeNull();
    // an adult: their own keys, and Jellyfin on the TV (mkt-i)
    expect(asked).toEqual([
      '/api/videos/library',
      '/api/media/online',
      '/api/videos/tv',
      '/api/music/phone',
      '/api/music/own',
    ]);
    expect(own.ownKeys).toBe(false);
    answers['/api/videos/library'] = lib();
    answers['/api/videos/online'] = ONLINE;
    answers['/api/videos/ratings'] = RATINGS;
    answers['/api/dlna'] = { enabled: true };
    answers['/api/cast/settings'] = new Error('refused');
    answers['/api/media/online'] = { tmdb: { key_set: true } };
    const all = await set.loadSettings((u) => answer(u));
    expect(all.online).toEqual(ONLINE);
    expect(all.ratings).toEqual(RATINGS);
    expect(all.net).toEqual({ dlna: true, cast: null });
    expect(all.ownKeys).toBe(true);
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
    /** @type {HTMLElement} */ (body.querySelector('[data-vlib-more]')).focus();
    await vi.advanceTimersByTimeAsync(4000);
    expect(get).toHaveBeenCalledWith('/api/videos/library');
    expect(body.querySelector('[data-vonl="tmdb:key"]')).toBe(key);
    expect(key.value).toBe('half-typed');
    expect(document.activeElement?.matches('[data-vlib-more]')).toBe(true);
    expect(body.querySelector('[data-vset-pill]')?.textContent).toBe('Reading Films… Files read so far: 5.');
    await vi.advanceTimersByTimeAsync(4000); // asks again while reading
    expect(body.querySelector('[data-vlib-status]')?.textContent).toBe(''); // nothing to say while idle
    expect(body.querySelector('[data-vset-pill]')?.textContent).toBe('1 folder · 3 videos');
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
    expect(sel('subSize').closest('label')?.textContent).toContain('Size');
    expect(sel('quality').closest('label')?.textContent).toContain('Quality when converting');
    const made = /** @type {HTMLInputElement} */ (body.querySelector('[data-vset-pref="subStyle"][value="made"]'));
    expect(made.checked).toBe(true); // styled subtitles as the film made them until the person picks
    const skip = /** @type {HTMLInputElement} */ (body.querySelector('[data-vset-pref="autoSkip"]'));
    expect(skip.checked).toBe(false); // skipping intros by themselves is off until turned on

    const bound = set.bindSettings({ body, get: vi.fn(), data: d, reload: vi.fn() });
    sel('quality').value = 'auto';
    sel('quality').dispatchEvent(new Event('change', { bubbles: true }));
    sel('subPos').value = 'top';
    sel('subPos').dispatchEvent(new Event('change', { bubbles: true }));
    box.checked = false;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    const mine = /** @type {HTMLInputElement} */ (body.querySelector('[data-vset-pref="subStyle"][value="mine"]'));
    mine.checked = true;
    mine.dispatchEvent(new Event('change', { bubbles: true }));
    skip.checked = true;
    skip.dispatchEvent(new Event('change', { bubbles: true }));
    const now = prefs.loadPrefs();
    expect([now.quality, now.subPos, now.surround, now.subSize, now.subStyle, now.autoSkip]).toEqual([
      null,
      'top',
      false,
      'l',
      'mine',
      true,
    ]);
    await vi.advanceTimersByTimeAsync(prefs.SEND_DELAY_MS);
    const sent = calls.filter((c) => c[0] === 'PUT' && c[1] === '/api/auth/me/preferences');
    expect(sent.length).toBe(1);
    expect(sent[0][2].player).toMatchObject({
      quality: null,
      subPos: 'top',
      surround: false,
      subSize: 'l',
      subStyle: 'mine',
      autoSkip: true,
    });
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
    bound.destroy();
  });

  it('savePref turns each control into the choice the player keeps', () => {
    const save = vi.fn((x) => x);
    const el = (name, value, checked = false) => /** @type {any} */ ({ dataset: { vsetPref: name }, value, checked });
    expect(set.savePref(el('quality', 'phone'), save)).toEqual({ quality: 'phone' });
    expect(set.savePref(el('quality', 'auto'), save)).toEqual({ quality: null });
    expect(set.savePref(el('surround', '', true), save)).toEqual({ surround: true });
    expect(set.savePref(el('subBg', 'none'), save)).toEqual({ subBg: 'none' });
    expect(set.savePref(el('autoSkip', '', true), save)).toEqual({ autoSkip: true });
    expect(set.savePref(el('subStyle', 'mine'), save)).toEqual({ subStyle: 'mine' });
  });
});
