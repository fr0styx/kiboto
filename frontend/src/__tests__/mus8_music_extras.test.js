// music-8: Settings › Apps › Music's Bring over from Navidrome (administrators) and each person's Online
// extras (never a kid). Drawn by music-extras.js (its own words) into the spots music-own.js leaves: where
// Navidrome's data is or why not, the button off with a reason while it can't run, the run followed until
// it is done, what came over per person and the songs not found (folded); the extras switch, off until
// turned on, put back when the server refuses.
import { describe, it, expect, vi, afterEach } from 'vitest';

const ext = await import('../components/music-extras.js');
const own = await import('../components/music-own.js');

const ADMIN = {
  on: true,
  admin: true,
  may_use: true,
  may_extras: true,
  extras: false,
  user: 'alex',
  passwords: [],
  keys: [],
  home: { on: false, folder: '', songs: 0 },
  playlists: [],
  shared_playlists: [],
  library_folders: [],
  formats: ['mp3'],
};
const KID = { ...ADMIN, admin: false, may_extras: false, user: 'jo' };
const LAST = {
  at: 1765800000,
  by: 'alex',
  people: [
    { name: 'sam', stars: 120, plays: 2301, ratings: 45, playlists_made: 3, playlists_updated: 1, missing: 8 },
    { name: 'alex', stars: 4, plays: 0, ratings: 0, playlists_kept: 1, missing: 0 },
  ],
  nobody: ['ghost'],
  matched: { path: 4980, tags: 12, missing: 8 },
  missing: [{ title: 'Gone song', artist: 'Lost Band', album: 'Lost' }],
};
const FOUND = { found: true, folder: '/mnt/user/appdata/navidrome', running: false, error: '', last: null };

afterEach(() => {
  document.body.innerHTML = '';
  vi.useRealTimers();
});

function mount(markup) {
  const root = document.createElement('div');
  root.innerHTML = markup;
  document.body.append(root);
  return root;
}

describe('where the spots are', () => {
  it('leaves the import to administrators and the extras to people who may have them, while the server is on', () => {
    expect(String(own.ownCardHtml(ADMIN))).toContain('data-mimport');
    expect(String(own.ownCardHtml(ADMIN))).toContain('data-mextras');
    expect(String(own.ownCardHtml({ ...ADMIN, admin: false }))).not.toContain('data-mimport');
    expect(String(own.ownCardHtml({ ...ADMIN, admin: false }))).toContain('data-mextras');
    expect(String(own.ownCardHtml(KID))).not.toContain('data-mextras');
    expect(String(own.ownCardHtml({ ...ADMIN, on: false }))).not.toContain('data-mextras');
  });

  it('loads the part only when a spot is there', async () => {
    const root = mount('<div></div>');
    expect(await own.fillExtras(root, ADMIN, { get: vi.fn() })).toBe(false);
    expect(await own.fillExtras(null, ADMIN)).toBe(false);
    const full = mount('<div data-mextras></div>');
    expect(await own.fillExtras(full, ADMIN, { get: vi.fn() })).toBe(true);
    expect(full.textContent).toContain('Online extras');
  });
});

describe('Bring over from Navidrome', () => {
  it('says where Navidrome’s data is, or why there is none, and keeps the button off with a reason', () => {
    const found = String(ext.importHtml(FOUND));
    expect(found).toContain('Bring over from Navidrome');
    expect(found).toContain('Navidrome’s data: appdata › navidrome');
    expect(found).not.toContain('disabled');
    const none = String(ext.importHtml({ found: false, why: 'music_import_not_installed', running: false }));
    expect(none).toContain('Navidrome is not installed');
    expect(none).toContain('disabled title="Navidrome’s data was not found."');
    const odd = String(ext.importHtml({ found: false, why: 'something_new', message: 'Plain words', running: false }));
    expect(odd).toContain('Plain words');
    const busy = String(ext.importHtml({ ...FOUND, running: true }));
    expect(busy).toContain('Bringing it over now');
    expect(busy).toContain('disabled title="Kiboto is bringing it over now."');
    const stopped = String(ext.importHtml({ ...FOUND, error: 'music_import_failed' }));
    expect(stopped).toContain('class="mus-row-n is-err"');
    expect(stopped).toContain('The import stopped before it was done');
    expect(ext.folderWords('/data/nd')).toBe('data › nd');
  });

  it('shows what came over per person, the accounts with nobody here and the songs not found, folded', async () => {
    const root = mount('<div data-mimport></div>');
    const get = vi.fn(async () => ({ ...FOUND, last: LAST }));
    await ext.fill(root, ADMIN, { get });
    expect(get).toHaveBeenCalledWith('/api/music/own/import');
    const text = root.textContent || '';
    expect(text).toContain('Last brought over');
    expect(text).toContain('Playlists: 4 · Stars: 120 · Play counts: 2,301 · Ratings: 45');
    expect(text).toContain('Songs not found here: 8');
    expect(text).toContain('left as they are: 1');
    expect(text).toContain('Songs found by their place: 4,980 · by their tags: 12 · not found: 8');
    expect(text).toContain('Navidrome accounts with no person of that user name here: ghost');
    const list = /** @type {HTMLElement} */ (root.querySelector('#mexi-miss'));
    expect(list.querySelector('.mexi-miss')).not.toBeNull();
    expect(list.hidden).toBe(true);
    const fold = /** @type {HTMLElement} */ (root.querySelector('[data-mimport-more]'));
    fold.click();
    expect(fold.getAttribute('aria-expanded')).toBe('true');
    expect(list.hidden).toBe(false);
    expect(list.textContent).toContain('Gone song · Lost Band · Lost');
    fold.click();
    expect(list.hidden).toBe(true);
    const nobody = String(ext.importHtml({ ...FOUND, last: { ...LAST, people: [], nobody: [], missing: [] } }));
    expect(nobody).toContain('Nobody in Navidrome has a user name of a person here.');
    expect(nobody).not.toContain('data-mimport-more');
  });

  it('starts it, follows it until it is done and says so', async () => {
    vi.useFakeTimers();
    const root = mount('<div data-mimport></div>');
    const states = [
      { ...FOUND, running: true },
      { ...FOUND, last: LAST },
    ];
    const get = vi.fn(async () => FOUND);
    const post = vi.fn(async () => ({ ...FOUND, running: true }));
    await ext.fill(root, ADMIN, { get, post });
    /** @type {HTMLElement} */ (root.querySelector('[data-mimport-go]')).click();
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/music/own/import', {}));
    await vi.waitFor(() => expect(root.textContent).toContain('Bringing it over now'));
    get.mockImplementation(async () => /** @type {any} */ (states.shift()));
    await vi.advanceTimersByTimeAsync(2000);
    await vi.advanceTimersByTimeAsync(2000);
    await vi.waitFor(() => expect(root.querySelector('[data-mimport-said]')?.textContent).toContain('Done.'));
    expect(root.textContent).toContain('Last brought over');
    expect(document.activeElement).toBe(root.querySelector('#mus-imp-h'));
  });

  it('says why when it can’t start, or when it stopped, in the error colour', async () => {
    vi.useFakeTimers();
    const root = mount('<div data-mimport></div>');
    const get = vi.fn(async () => FOUND);
    const post = vi.fn(async () => {
      throw Object.assign(new Error('x'), { error: 'music_import_running' });
    });
    await ext.fill(root, ADMIN, { get, post });
    const go = /** @type {HTMLElement} */ (root.querySelector('[data-mimport-go]'));
    go.click();
    await vi.waitFor(() =>
      expect(root.querySelector('[data-mimport-said]')?.textContent).toBe(
        'An import from Navidrome is running already.'
      )
    );
    expect(root.querySelector('[data-mimport-said]')?.classList.contains('is-err')).toBe(true);
    expect(go.hasAttribute('disabled')).toBe(false);
    // it ran, then stopped
    post.mockImplementation(async () => ({ ...FOUND, running: true }));
    get.mockImplementation(async () => ({ ...FOUND, error: 'music_import_damaged' }));
    go.click();
    await vi.advanceTimersByTimeAsync(2000);
    await vi.waitFor(() =>
      expect(root.querySelector('[data-mimport-said]')?.textContent).toContain('could not be read')
    );
    // the page could not ask
    get.mockImplementation(async () => {
      throw new Error('offline');
    });
    post.mockImplementation(async () => ({ ...FOUND, running: true }));
    /** @type {HTMLElement} */ (root.querySelector('[data-mimport-go]')).click();
    await vi.advanceTimersByTimeAsync(2000);
    await vi.waitFor(() => expect(root.querySelector('[data-mimport-said]')?.textContent).toContain('offline'));
  });

  it('follows an import already running when the page opens, and draws nothing when the state can’t be read', async () => {
    vi.useFakeTimers();
    const root = mount('<div data-mimport></div>');
    const get = vi.fn(async () => ({ ...FOUND, running: true }));
    await ext.fill(root, ADMIN, { get });
    expect(root.textContent).toContain('Bringing it over now');
    get.mockImplementation(async () => ({ ...FOUND, last: LAST }));
    await vi.advanceTimersByTimeAsync(2000);
    await vi.waitFor(() => expect(root.textContent).toContain('Last brought over'));
    const empty = mount('<div data-mimport></div>');
    await ext.fill(empty, ADMIN, {
      get: async () => {
        throw new Error('x');
      },
    });
    expect(empty.querySelector('[data-mimport]')?.innerHTML).toBe('');
    const notAdmin = mount('<div data-mimport></div>');
    await ext.fill(notAdmin, { ...ADMIN, admin: false }, { get });
    expect(notAdmin.querySelector('[data-mimport]')?.innerHTML).toBe('');
  });
});

describe('Online extras', () => {
  it('is off until the person turns it on and says only names are sent', () => {
    const off = String(ext.extrasHtml(ADMIN));
    expect(off).toContain('Online extras for my players');
    expect(off).toContain('MusicBrainz');
    expect(off).toContain('LRCLIB');
    expect(off).toContain('Only artist, album and song names');
    expect(off).not.toContain('checked');
    expect(off).toContain('Off: your players get only what is in your music.');
    expect(String(ext.extrasHtml({ ...ADMIN, extras: true }))).toContain('checked');
  });

  it('turns it on, and puts the switch back with the reason when the server refuses', async () => {
    const root = mount('<div data-mextras></div>');
    const put = vi.fn(async () => ({ ...ADMIN, extras: true }));
    const heard = [];
    await ext.fill(root, ADMIN, { put }, (o) => heard.push(o));
    const sw = /** @type {HTMLInputElement} */ (root.querySelector('[data-mextras-switch]'));
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(heard).toHaveLength(1));
    expect(put).toHaveBeenCalledWith('/api/music/own/extras', { on: true });
    expect(root.textContent).toContain('On for you.');
    expect(document.activeElement).toBe(root.querySelector('[data-mextras-switch]'));
    put.mockImplementationOnce(async () => {
      throw Object.assign(new Error('x'), { error: 'music_extras_not_for_kids' });
    });
    const again = /** @type {HTMLInputElement} */ (root.querySelector('[data-mextras-switch]'));
    again.checked = false;
    again.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(root.querySelector('[data-mextras-said]')?.textContent).toBe('Online extras are not for kids’ accounts.')
    );
    expect(again.checked).toBe(true);
    expect(root.querySelector('[data-mextras-said]')?.classList.contains('is-err')).toBe(true);
    // another change on the page is not the switch's
    root.querySelector('section')?.dispatchEvent(new Event('change', { bubbles: true }));
    expect(put).toHaveBeenCalledTimes(2);
  });

  it('is never drawn for a kid', async () => {
    const root = mount('<div data-mextras></div>');
    await ext.fill(root, KID, {});
    expect(root.querySelector('[data-mextras]')?.innerHTML).toBe('');
  });
});
