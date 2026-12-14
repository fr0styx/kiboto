/** Photo settings: the gear, For me for everyone, Household for administrators only, and what the
 *  settings change in Photos (the sidebar, On this day, search, album links). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const calls = [];
let answers = {};
const answer = async (method, url, body) => {
  calls.push([method, url, body]);
  const path = url.split('?')[0];
  const found = answers[`${method} ${path}`] ?? answers[path];
  if (found instanceof Error) throw found;
  return typeof found === 'function' ? found(url, body) : found;
};
vi.mock('../api.js', () => ({
  api: {
    get: (url) => answer('GET', url),
    put: (url, body) => answer('PUT', url, body),
    post: (url, body) => answer('POST', url, body),
    delete: (url) => answer('DELETE', url),
  },
}));
const toasts = [];
const prompts = [];
vi.mock('../toast.js', () => ({
  showToast: (msg, type) => toasts.push([msg, type]),
  showConfirmToast: vi.fn((title, msg, ok) => ok()),
  showDangerConfirm: vi.fn((title, msg, ok) => ok()),
  showPromptToast: vi.fn((title, msg, def, ok, cancel, opts) => {
    prompts.push(opts);
    ok('s3cret word');
  }),
}));
vi.mock('../components/dock.js', () => ({
  makeDraggable: vi.fn(),
  bringToFront: vi.fn(),
  applyWindowSnap: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
vi.mock('../components/file-preview-modal.js', () => ({ openFilePreviewModal: vi.fn() }));

const app = await import('../components/photos-app/photos-app.js');
const settings = await import('../components/photos-app/settings.js');
const shared = await import('../components/photos-app/shared-albums.js');
const grid = await import('../components/photos-app/grid.js');
const row = await import('../components/management/photo-settings-row.js');
const kibf = await import('../components/management/kib-folders.js');

const flush = async () => {
  for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
};
const ME = {
  start: 'timeline',
  order: 'newest',
  group: 'day',
  people: true,
  hidden_people: [],
  on_this_day: true,
  year_albums: false,
  skip_dates: [],
  map: true,
  map_detail: 'normal',
  my_uploads: true,
  link_days: 30,
  link_password: false,
};
const HOUSE = {
  raw: false,
  jxl: false,
  immich: false,
  auto_add: true,
  jxl_decoder: false,
  folders: [
    { path: '/mnt/user/Photos', apps: 'both' },
    { path: '/mnt/user/Scans', apps: 'photos' },
    { path: '/mnt/user/Films', apps: 'videos' },
  ],
  indexing: { state: 'waiting', files: 3, waiting: 1, photos: 12 },
};
const overview = (prefs = ME, admin = true) => ({
  index: true,
  photos: 3,
  is_admin: admin,
  can_link: true,
  can_name: true,
  me: 'ann',
  prefs,
});
const sheet = () => document.querySelector('[data-pa-settings]');
const panel = () => document.querySelector('[data-set-panel]');
const change = (el, value) => {
  if (typeof value === 'boolean') el.checked = value;
  else el.value = value;
  el.dispatchEvent(new Event('change'));
};

beforeEach(() => {
  calls.length = 0;
  toasts.length = 0;
  prompts.length = 0;
  document.body.innerHTML = '';
  app.S.view = 'timeline';
  app.S.pick = null;
  answers = {
    '/api/photos/overview': overview(),
    '/api/photos/timeline': { total: 0, next_offset: null, days: [] },
    '/api/photos/settings': { me: { ...ME }, is_admin: true, household: structuredClone(HOUSE), immich: { on: false } },
    '/api/photos/people': {
      people: [
        { person_id: 4, name: 'Den' },
        { person_id: 5, name: '' },
      ],
    },
    'PUT /api/photos/settings/me': (url, body) => ({ me: { ...ME, ...body } }),
    'PUT /api/photos/settings/household': (url, body) => ({ ...HOUSE, ...body }),
    'POST /api/ai/folders': { status: 'ok' },
    'POST /api/photos/settings/scan': {
      reading: ['/mnt/user/Photos'],
      waiting: ['/mnt/user/Scans'],
      indexing: HOUSE.indexing,
    },
  };
});
afterEach(() => {
  delete window.openFolderBrowser;
  delete window.openManagementSection;
});

describe('the sheet', () => {
  it('opens from the gear with For me, and Household for an administrator', async () => {
    await app.openPhotos();
    document.querySelector('[data-pa-gear]').click();
    await vi.waitFor(() => expect(sheet()).not.toBeNull()); // the sheet's module loads lazily
    await flush();
    const tabs = [...sheet().querySelectorAll('[role="tab"]')].map((b) => b.dataset.setTab);
    expect(tabs).toEqual(['me', 'household']);
    expect(panel().querySelector('[data-pref="group"]').value).toBe('day');
    sheet().querySelector('[data-set-tab="household"]').click();
    expect(panel().querySelector('[data-sec="folders"]')).not.toBeNull();
    expect(sheet().querySelector('[data-set-tab="household"]').getAttribute('aria-selected')).toBe('true');
    sheet().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(sheet()).toBeNull();
  });

  it("opens from the Library row's own gear too (a phone draws no title bar), under the big Library title", async () => {
    await app.openPhotos();
    await vi.waitFor(() => expect(document.querySelector('[data-pa-tools-gear]')).not.toBeNull());
    const title = /** @type {HTMLElement} */ (document.querySelector('[data-pa-tools] .pa-tools-title'));
    expect(title.textContent).toBe('Library');
    expect(title.getAttribute('aria-hidden')).toBe('true'); // the tab and the sidebar already name it
    expect(document.getElementById('photos-window')?.dataset.phoneHead).toBe('1');
    const gear = /** @type {HTMLElement} */ (document.querySelector('[data-pa-tools-gear]'));
    expect(gear.getAttribute('aria-label')).toBe('Photo settings');
    gear.click();
    await vi.waitFor(() => expect(sheet()).not.toBeNull());
  });

  it('shows no Household tab to anyone else', async () => {
    answers['/api/photos/overview'] = overview(ME, false);
    answers['/api/photos/settings'] = { me: { ...ME }, is_admin: false, household: null };
    await app.openPhotos({ settings: 'household' });
    await vi.waitFor(() => expect(sheet()).not.toBeNull());
    expect(sheet().querySelector('[data-set-tab="household"]')).toBeNull();
    expect(panel().querySelector('[data-sec="looks"]')).not.toBeNull();
    sheet().querySelector('[data-set-close]').click();
    expect(sheet()).toBeNull();
  });

  it('asks for the people to hide only while face recognition is on', async () => {
    const asked = () => calls.filter(([m, u]) => m === 'GET' && u.startsWith('/api/photos/people')).length;
    answers['/api/photos/overview'] = { ...overview(), faces: { enabled: false } };
    await app.openPhotos({ settings: 'me' });
    await vi.waitFor(() => expect(panel()?.querySelector('[data-sec="people"]')).toBeTruthy());
    expect(asked()).toBe(0); // the server would refuse it (409) and the console would show an error
    expect(panel().querySelector('[data-hide-pid]')).toBeNull();
    answers['/api/photos/overview'] = { ...overview(), faces: { enabled: true } };
    await app.openPhotos({ settings: 'me' });
    await vi.waitFor(() => expect(panel()?.querySelector('[data-hide-pid="4"]')).toBeTruthy());
    expect(asked()).toBe(1);
  });

  it('says when the settings cannot be read', async () => {
    await app.openPhotos();
    answers['/api/photos/settings'] = new Error('settings down');
    expect(await app.showSettings()).toBeNull();
    expect(toasts.at(-1)).toEqual(['settings down', 'error']);
  });
});

describe('keyboard and screen readers (OS10-UI-7)', () => {
  it('a change keeps the focus on its control; Tab and Escape stay in the sheet; closing returns to the gear', async () => {
    await app.openPhotos();
    const gear = document.querySelector('[data-pa-gear]');
    gear.click();
    await vi.waitFor(() => expect(panel()?.querySelector('[data-pref="map"]')).toBeTruthy());
    await flush();
    const box = panel().querySelector('[data-pref="map"]');
    box.focus();
    change(box, false);
    await flush();
    const now = panel().querySelector('[data-pref="map"]');
    expect(now).not.toBe(box); // drawn again
    expect(document.activeElement).toBe(now);
    panel().querySelector('[data-skip-day]').value = '2024-07-04';
    const add = panel().querySelector('[data-skip-add]');
    add.focus();
    add.click();
    await flush();
    expect(document.activeElement).toBe(panel().querySelector('[data-skip-add]'));
    const drop = panel().querySelector('[data-skip-drop]');
    drop.focus();
    drop.click(); // the control is gone after the redraw: the panel holds the focus
    await flush();
    expect(sheet().contains(document.activeElement)).toBe(true);
    const last = [...sheet().querySelectorAll('button:not([disabled]), input:not([disabled]), select')].at(-1);
    last.focus();
    last.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
    expect(sheet().contains(document.activeElement)).toBe(true); // wraps, never into the grid below
    document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(sheet()).toBeNull();
    expect(document.activeElement).toBe(gear);
  });

  it('sameControl finds a control by its first data attribute', () => {
    const el = document.createElement('input');
    el.setAttribute('data-hide-pid', '4');
    expect(settings.sameControl(el)).toBe('[data-hide-pid="4"]');
    const b = document.createElement('button');
    b.setAttribute('data-pref-reset', '');
    expect(settings.sameControl(b)).toBe('[data-pref-reset]');
    expect(settings.sameControl(document.createElement('div'))).toBe('');
  });
});

describe('For me', () => {
  it('saves each choice at once and Photos follows it', async () => {
    await app.openPhotos({ settings: 'me' });
    await vi.waitFor(() => expect(panel()?.querySelector('[data-pref]')).toBeTruthy());
    await flush();
    change(panel().querySelector('[data-pref="map"]'), false);
    await flush();
    expect(calls.find((c) => c[0] === 'PUT')[2]).toEqual({ map: false });
    expect(document.querySelector('.pa-nav [data-view="map"]').hidden).toBe(true);
    change(panel().querySelector('[data-pref="link_days"]'), '7');
    await flush();
    expect(calls.filter((c) => c[0] === 'PUT').at(-1)[2]).toEqual({ link_days: 7 });
    change(panel().querySelector('[data-pref="group"]'), 'month');
    await flush();
    expect(calls.filter((c) => c[0] === 'PUT').at(-1)[2]).toEqual({ group: 'month' });
  });

  it('Show Memories is on until the person turns it off, and says it shows only photos they may open', async () => {
    await app.openPhotos({ settings: 'me' });
    await vi.waitFor(() => expect(panel()?.querySelector('[data-pref="memories"]')).toBeTruthy());
    await flush();
    const box = panel().querySelector('[data-pref="memories"]');
    expect(box.checked).toBe(true); // ME has no memories key: on, as the boards draw it
    expect(panel().querySelector('[data-sec="memories"]').textContent).toContain(
      'Memories show only photos you may open.'
    );
    change(box, false);
    await flush();
    expect(calls.filter((c) => c[0] === 'PUT').at(-1)[2]).toEqual({ memories: false });
    expect(panel().querySelector('[data-pref="memories"]').checked).toBe(false);
  });

  it('hides people, shows everyone again, skips dates and opens phone backup', async () => {
    window.openManagementSection = vi.fn();
    answers['PUT /api/photos/settings/me'] = (url, body) => ({
      me: { ...ME, hidden_people: [4], skip_dates: ['12-25'], ...body },
    });
    await app.openPhotos({ settings: 'me', section: 'people' });
    await vi.waitFor(() => expect(panel()?.querySelector('[data-hide-pid="4"]')).toBeTruthy());
    expect(panel().textContent).toContain('Unnamed');
    change(panel().querySelector('[data-hide-pid="4"]'), true);
    await flush();
    expect(calls.filter((c) => c[0] === 'PUT').at(-1)[2]).toEqual({ hidden_people: [4] });
    panel().querySelector('[data-pref-reset]').click();
    await flush();
    expect(calls.filter((c) => c[0] === 'PUT').at(-1)[2]).toEqual({ hidden_people: [] });
    panel().querySelector('[data-skip-day]').value = '2024-07-04';
    panel().querySelector('[data-skip-add]').click();
    await flush();
    expect(calls.filter((c) => c[0] === 'PUT').at(-1)[2].skip_dates).toContain('07-04');
    panel().querySelector('[data-skip-drop="12-25"]').click();
    await flush();
    expect(calls.filter((c) => c[0] === 'PUT').at(-1)[2].skip_dates).not.toContain('12-25');
    panel().querySelector('[data-open-backup]').click();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-sec-system-group', 'mgmt-pane-backups');
    answers['PUT /api/photos/settings/me'] = new Error('no save');
    change(panel().querySelector('[data-pref="order"]'), 'oldest');
    await flush();
    expect(toasts.at(-1)).toEqual(['no save', 'error']);
  });

  it('turns the views the person switched off out of the sidebar', async () => {
    answers['/api/photos/overview'] = overview({ ...ME, people: false, on_this_day: false, memories: false });
    await app.openPhotos({ view: 'people' });
    expect(document.querySelector('.pa-nav [data-view="people"]').hidden).toBe(true);
    expect(document.querySelector('.pa-nav [data-view="memories"]').hidden).toBe(true); // nothing left in it
    expect(app.S.view).toBe('timeline'); // a view turned off is not opened
    expect(app.hiddenViews(null)).toEqual([]);
  });
});

describe('Household', () => {
  const openHousehold = async (section = 'folders') => {
    await app.openPhotos({ settings: 'household', section });
    await vi.waitFor(() => expect(panel()?.querySelector('[data-sec="folders"]')).toBeTruthy());
  };

  it('ticks the app for each folder and takes folders out of Photos', async () => {
    await openHousehold();
    expect(panel().querySelector('[data-folder-out="/mnt/user/Films"]')).toBeNull(); // Videos only: not in Photos
    change(panel().querySelector('[data-apps="/mnt/user/Photos"]'), 'photos');
    await flush();
    expect(calls.find((c) => c[1] === '/api/ai/folders')[2]).toEqual({
      target: 'watched',
      action: 'apps',
      path: '/mnt/user/Photos',
      apps: 'photos',
    });
    panel().querySelector('[data-folder-out="/mnt/user/Photos"]').click();
    await flush();
    expect(calls.filter((c) => c[1] === '/api/ai/folders').at(-1)[2]).toMatchObject({ action: 'apps', apps: 'videos' });
    panel().querySelector('[data-folder-out="/mnt/user/Scans"]').click();
    await flush();
    expect(calls.filter((c) => c[1] === '/api/ai/folders').at(-1)[2]).toMatchObject({
      action: 'remove',
      path: '/mnt/user/Scans',
    });
  });

  it('adds a folder through the folder browser, never a typed path', async () => {
    await openHousehold();
    panel().querySelector('[data-folder-add]').click();
    expect(toasts.at(-1)[1]).toBe('warn'); // the browser is not loaded yet
    window.openFolderBrowser = vi.fn((start, done) => done('/mnt/user/Trips/'));
    panel().querySelector('[data-folder-add]').click();
    await flush();
    expect(calls.filter((c) => c[1] === '/api/ai/folders').at(-1)[2]).toEqual({
      target: 'watched',
      action: 'add',
      path: '/mnt/user/Trips',
      apps: 'both',
    });
    answers['POST /api/ai/folders'] = new Error('refused');
    panel().querySelector('[data-folder-add]').click();
    await flush();
    expect(toasts.at(-1)).toEqual(['refused', 'error']);
  });

  it('switches kinds of photo, Immich and new folders; JPEG XL says why it is off', async () => {
    await openHousehold('types');
    const jxl = panel().querySelector('[data-house="jxl"]');
    expect(jxl.disabled).toBe(true);
    expect(jxl.title).toMatch(/cannot read JPEG XL/);
    change(panel().querySelector('[data-house="raw"]'), true);
    await flush();
    expect(calls.find((c) => c[0] === 'PUT')[2]).toEqual({ raw: true });
    change(panel().querySelector('[data-house="immich"]'), true);
    await flush();
    expect(calls.filter((c) => c[0] === 'PUT').at(-1)[2]).toEqual({ immich: true });
    expect(panel().querySelector('[data-ix]').textContent).toMatch(/waiting for a drive.*Photos known: 12\./);
  });

  it('scans now without waking drives, and leads to the People settings', async () => {
    await openHousehold('indexing');
    panel().querySelector('[data-scan]').click();
    await flush();
    expect(calls.some((c) => c[1] === '/api/photos/settings/scan')).toBe(true);
    expect(toasts.at(-1)[0]).toMatch(/Folders waiting for a drive to wake: 1\./);
    answers['POST /api/photos/settings/scan'] = { reading: ['/a'], waiting: [], indexing: HOUSE.indexing };
    panel().querySelector('[data-scan]').click();
    await flush();
    expect(toasts.at(-1)[0]).toMatch(/is reading Photos/);
    answers['/api/photos/faces'] = { enabled: false };
    panel().querySelector('[data-open-people]').click();
    expect(sheet()).toBeNull();
    expect(app.S.view).toBe('people');
  });

  it('words for each reading state', () => {
    expect(settings.indexingText(null)).toBe('');
    expect(settings.indexingText({ state: 'reading', photos: 1, files: 1, waiting: 0 })).toMatch(
      /reading folders now.*Photos known: 1\./
    );
    expect(settings.indexingText({ state: 'idle' })).toMatch(/not reading/);
    expect(settings.indexingText({ state: 'other' })).toMatch(/not reading/);
  });

  it('counts the photos still waiting for a sharper, upright small picture, and says nothing at none', () => {
    const ix = { state: 'idle', photos: 9, files: 0, waiting: 0 };
    expect(settings.indexingText({ ...ix, sharper: 120 })).toMatch(
      /Photos known: 9\..*Photos waiting for a sharper, upright small picture: 120\. Each one is made while its drive is awake\.$/
    );
    expect(settings.indexingText({ ...ix, sharper: 0 })).not.toMatch(/sharper/);
  });
});

describe('what the settings change', () => {
  it('Memories says a skipped day, and Albums shows the year albums', async () => {
    answers['/api/photos/overview'] = overview({ ...ME, year_albums: true });
    answers['/api/photos/on-this-day'] = { years: [], skipped: true, year_albums: [{ year: 2021, count: 2 }] };
    answers['/api/photos/album'] = { total: 0, next_offset: null, days: [] };
    await app.openPhotos({ view: 'onthisday' });
    const view = document.querySelector('[data-pa-view]');
    expect(view.textContent).toMatch(/skip this day/);
    await app.openPhotos({ view: 'albums' });
    view.querySelector('[data-year="2021"]').click();
    await flush();
    expect(calls.at(-1)[1]).toContain('kind=year&key=2021');
  });

  it('search adds the person’s own Immich photos when the household turned that on', async () => {
    answers['/api/photos/search'] = {
      total: 0,
      next_offset: null,
      days: [],
      immich: [
        {
          id: 'a1',
          name: 'beach.jpg',
          thumbnail_url: '/api/immich/thumbnail/a1',
          immich_url: 'http://192.0.2.4/photos/a1',
        },
      ],
    };
    await app.openPhotos();
    const input = document.querySelector('[data-pa-search] input');
    input.value = 'beach';
    document.querySelector('[data-pa-search]').dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(document.querySelector('.pa-immich img').getAttribute('src')).toBe('/api/immich/thumbnail/a1');
    expect(app.immichHtml([])).toBe('');
  });

  it('heads days, months and years', () => {
    expect(grid.dayTitle('2023')).toBe('2023');
    expect(grid.dayTitle('2023-06')).toMatch(/June/);
    expect(grid.dayTitle('2023-06-01')).toMatch(/June/);
  });

  it('a link follows the person’s end and password choice', async () => {
    expect(shared.linkDays({ link_days: 7 })).toBe(7);
    expect(shared.linkDays({ link_days: 0 })).toBe(0);
    expect(shared.linkDays({})).toBe(30);
    answers['/api/photos/shared-albums/a1'] = {
      id: 'a1',
      title: 'Summer',
      can_manage: true,
      total: 0,
      days: [],
      hidden: 0,
    };
    answers['POST /api/photos/shared-albums/a1/link'] = { url: '/s/abc', count: 0, album_count: 0 };
    const main = document.createElement('div');
    document.body.append(main);
    const ctx = {
      main,
      overview: { can_link: true, can_album: true, me: 'ann', prefs: { ...ME, link_days: 0 } },
      showList: vi.fn(),
      pick: vi.fn(),
      pickFrom: vi.fn(),
      setView: vi.fn((v, then) => then?.()),
    };
    await shared.renderAlbum(ctx, 'a1');
    main.querySelector('[data-sa-act="link"]').click();
    await flush();
    expect(prompts[0].inputType).toBe('password');
    expect(calls.find((c) => c[1].endsWith('/link'))[2]).toMatchObject({ expires_hours: 0, password: 's3cret word' });
    expect(main.querySelector('.pa-link').textContent).toMatch(/and its password/);
  });
});

describe('the ways there', () => {
  it('Settings → My account has a row that opens Photo settings', async () => {
    document.body.innerHTML = '<div id="account-photos-mount"></div>';
    const made = row.installPhotoSettingsRow();
    expect(made).not.toBeNull();
    expect(row.installPhotoSettingsRow()).toBeNull(); // once
    made.querySelector('[data-open-photo-settings]').click();
    await vi.waitFor(() => expect(sheet()).not.toBeNull());
    document.body.innerHTML = '';
    expect(row.installPhotoSettingsRow()).toBeNull();
  });

  it('Kib’s folder list leads to Household → Folders', async () => {
    const mount = document.createElement('div');
    document.body.append(mount);
    const photos = vi.fn();
    kibf.renderKibFolders(mount, { watched_paths: [] }, { photos });
    mount.querySelector('[data-kibf-act="photos"]').click();
    expect(photos).toHaveBeenCalled();
    await row.openPhotoSettings({ tab: 'household', section: 'folders' });
    await vi.waitFor(() => expect(panel()?.querySelector('[data-sec="folders"]')).toBeTruthy());
  });
});
