/**
 * appcv-g: App Center → Settings → Where app data lives. "Change…" picks the pool apps installed from
 * now on keep their data on (administrators); "Offered at install" lists the shared folders an install
 * offers, and its editor changes them; the install dialog lists those folders ticked and sends only
 * the ones left ticked; an app's page says "Works on this Kiboto" and that the graphics chip speeds it
 * up when the app asks for one and this Kiboto has one.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', async (orig) => ({ ...(await orig()), showToast: vi.fn(), showBottomSheet: vi.fn() }));

const { api } = await import('../api.js');
const toast = await import('../toast.js');
const aset = await import('../components/apps-settings.js');
const place = await import('../components/apps-settings-place.js');
const picker = await import('../components/share-folder-picker.js');
const page = await import('../components/apps-page.js');
const { DockManager } = await import('../components/dock.js');
const cm = await import('../components/containers-manager.js');
const store = await import('../components/apps-store.js');
const { openRoute } = await import('../router.js');

const PLACES = {
  pools: [
    { id: 'tank', name: 'tank', folder: '/mnt/storage/tank/appdata', free_bytes: 400e9 },
    { id: 'fast', name: 'Apps (SSD)', folder: '/mnt/storage/fast/appdata', free_bytes: 412e9 },
  ],
  kiboto_folder: '/mnt/storage/tank/appdata',
  picked: '',
  shares: ['Downloads', 'Family', 'Media'],
};
const SETTINGS = {
  default_policy: 'notify',
  data_folder: '/mnt/storage/tank/appdata',
  new_data_folder: '/mnt/storage/fast/appdata',
  new_data_name: 'Apps (SSD)',
  new_data_free: 412e9,
  new_data_picked: true,
  new_data_away: false,
  offered: [
    { name: 'Media', read_only: true },
    { name: 'Downloads', read_only: false },
  ],
  gpu: true,
  registries: [],
};

let gets = {};

beforeEach(() => {
  gets = {};
  vi.spyOn(api, 'get').mockImplementation(async (url) => gets[String(url)] ?? []);
  vi.spyOn(api, 'put').mockResolvedValue({});
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
  document.body.innerHTML = '';
});

const settingsPage = () => {
  document.body.innerHTML = `<div id="w"><div id="aps-settings">${String(aset.settingsHtml())}</div></div>`;
  const w = /** @type {HTMLElement} */ (document.getElementById('w'));
  const noop = () => {};
  aset.bindAppsSettings(w, { onBack: noop, onDetails: noop, onView: noop, restore: noop, prune: noop, stacks: noop });
  return w;
};
const $ = (w, s) => /** @type {any} */ (w.querySelector(s));

describe('the words of the card', () => {
  it('says what an install offers as the board does', () => {
    const div = document.createElement('div');
    div.innerHTML = String(place.offeredHtml(SETTINGS.offered));
    expect(div.textContent).toBe('Offered at install: Media (read only) and Downloads.');
    expect([...div.querySelectorAll('b')].map((b) => b.textContent)).toEqual(['Media', 'Downloads']);
    div.innerHTML = String(
      place.offeredHtml([
        { name: 'A', read_only: false },
        { name: 'B', read_only: false },
        { name: 'C', read_only: true },
      ])
    );
    expect(div.textContent).toBe('Offered at install: A, B and C (read only).');
    div.innerHTML = String(place.offeredHtml([]));
    expect(div.textContent).toBe('Offered at install: no shared folders.');
  });

  it('gives the free space while it is known, else the folder it is in', () => {
    expect(place.placeNote({ new_data_free: 412e9 }, 'In /mnt/storage/fast')).toMatch(/^\d+ GB free$/);
    expect(place.placeNote({ new_data_free: null }, 'In /mnt/storage/fast')).toBe('In /mnt/storage/fast');
    expect(place.placeNote({}, '')).toBe('');
  });
});

describe('Where app data lives on Settings', () => {
  it('shows the pool new apps go to, its free space, and what an install offers', () => {
    const w = settingsPage();
    aset.showHousehold(w, SETTINGS);
    expect($(w, '#aps-set-folder').textContent).toBe('Apps (SSD)');
    expect($(w, '#aps-set-folder').getAttribute('title')).toBe('/mnt/storage/fast/appdata');
    expect($(w, '#aps-set-folder-where').textContent).toMatch(/^\d+ GB free$/);
    expect($(w, '#aps-set-place-away').hidden).toBe(true);
    expect($(w, '#aps-set-offered').textContent).toBe('Offered at install: Media (read only) and Downloads.');
    expect($(w, '[data-aps-place-change]').textContent).toBe('Change…');
    expect($(w, '[data-aps-place-change]').classList.contains('aps-set-admin')).toBe(true); // administrators only
    // a picked pool that is away; an older server that knows only Kiboto's own place
    aset.showHousehold(w, { ...SETTINGS, new_data_away: true });
    expect($(w, '#aps-set-place-away').hidden).toBe(false);
    aset.showHousehold(w, { default_policy: 'notify', data_folder: '/srv/appdata', registries: [] });
    expect($(w, '#aps-set-folder').textContent).toBe('appdata');
    expect($(w, '#aps-set-folder-where').textContent).toBe('In /srv');
  });

  it('Change… lists the pools, Kiboto’s choice first, and saves the one picked', async () => {
    gets['/api/docker/app-center/places'] = PLACES;
    api.put.mockResolvedValue({ ...SETTINGS, new_data_name: 'Apps (SSD)' });
    const w = settingsPage();
    aset.showHousehold(w, { ...SETTINGS, new_data_folder: '/mnt/storage/tank/appdata', new_data_name: 'tank' });
    $(w, '[data-aps-place-change]').click();
    await vi.waitFor(() => expect($(w, '#aps-set-place-pick').hidden).toBe(false));
    expect($(w, '[data-aps-place-change]').getAttribute('aria-expanded')).toBe('true');
    const radios = [...w.querySelectorAll('input[name="aps-set-place"]')];
    expect(radios.map((r) => /** @type {HTMLInputElement} */ (r).value)).toEqual(['', '/mnt/storage/fast/appdata']);
    expect(/** @type {HTMLInputElement} */ (radios[0]).checked).toBe(true);
    expect($(w, '#aps-set-place-pick').textContent).toContain('Kiboto’s choice');
    expect($(w, '#aps-set-place-pick').textContent).toContain('Nothing is copied or moved.');
    /** @type {HTMLInputElement} */ (radios[1]).checked = true;
    $(w, '[data-aps-place-save]').click();
    await vi.waitFor(() => expect($(w, '#aps-set-place-pick').hidden).toBe(true));
    expect(api.put).toHaveBeenCalledWith('/api/docker/app-center/new-place', { folder: '/mnt/storage/fast/appdata' });
    expect($(w, '#aps-set-folder').textContent).toBe('Apps (SSD)');
    expect(toast.showToast).toHaveBeenCalledWith('Saved.', 'success');
    // Cancel closes it; a refusal is said and the picker stays open
    $(w, '[data-aps-place-change]').click();
    await vi.waitFor(() => expect($(w, '#aps-set-place-pick').hidden).toBe(false));
    $(w, '[data-aps-place-cancel]').click();
    expect($(w, '#aps-set-place-pick').hidden).toBe(true);
    $(w, '[data-aps-place-change]').click();
    await vi.waitFor(() => expect($(w, '#aps-set-place-pick').hidden).toBe(false));
    api.put.mockRejectedValueOnce(new Error('Kiboto can’t write to tank. Pick another place.'));
    $(w, '[data-aps-place-save]').click();
    await vi.waitFor(() =>
      expect(toast.showToast).toHaveBeenCalledWith('Kiboto can’t write to tank. Pick another place.', 'error')
    );
    expect($(w, '#aps-set-place-pick').hidden).toBe(false);
    $(w, '[data-aps-place-change]').click(); // a second click closes it
    expect($(w, '#aps-set-place-pick').hidden).toBe(true);
  });

  it('with no other pool says so; a list that can’t be read is said', async () => {
    gets['/api/docker/app-center/places'] = { ...PLACES, pools: [PLACES.pools[0]] };
    const w = settingsPage();
    $(w, '[data-aps-place-change]').click();
    await vi.waitFor(() => expect($(w, '#aps-set-place-pick').textContent).toContain('No other pool can take apps.'));
    $(w, '[data-aps-place-cancel]').click();
    api.get.mockRejectedValueOnce(new Error('Only administrators change where new apps keep their data.'));
    $(w, '[data-aps-place-change]').click();
    await vi.waitFor(() =>
      expect(toast.showToast).toHaveBeenCalledWith(
        'Only administrators change where new apps keep their data.',
        'error'
      )
    );
    expect($(w, '#aps-set-place-pick').hidden).toBe(true);
  });

  it('the offered list’s editor: each shared folder not offered, read only or read and write', async () => {
    gets['/api/docker/app-center/places'] = PLACES;
    api.put.mockResolvedValue({ ...SETTINGS, offered: [{ name: 'Family', read_only: true }] });
    const w = settingsPage();
    aset.showHousehold(w, SETTINGS);
    $(w, '[data-aps-offered]').click();
    await vi.waitFor(() => expect($(w, '#aps-set-offer-edit').hidden).toBe(false));
    const sels = /** @type {HTMLSelectElement[]} */ ([...w.querySelectorAll('select[data-aps-offer]')]);
    expect(sels.map((s) => [s.dataset.apsOffer, s.value])).toEqual([
      ['Downloads', 'rw'],
      ['Family', ''],
      ['Media', 'ro'],
    ]);
    sels[0].value = '';
    sels[1].value = 'ro';
    sels[2].value = '';
    expect(place.offeredFrom($(w, '#aps-set-offer-edit'))).toEqual([{ name: 'Family', read_only: true }]);
    $(w, '[data-aps-offer-save]').click();
    await vi.waitFor(() => expect($(w, '#aps-set-offer-edit').hidden).toBe(true));
    expect(api.put).toHaveBeenCalledWith('/api/docker/app-center/offered', {
      folders: [{ name: 'Family', read_only: true }],
    });
    expect($(w, '#aps-set-offered').textContent).toBe('Offered at install: Family (read only).');
    $(w, '[data-aps-offered]').click();
    await vi.waitFor(() => expect($(w, '#aps-set-offer-edit').hidden).toBe(false));
    $(w, '[data-aps-offer-cancel]').click();
    expect($(w, '#aps-set-offer-edit').hidden).toBe(true);
  });

  it('with no shared folder yet says so', () => {
    const div = document.createElement('div');
    div.innerHTML = String(place.offeredEditorHtml([], []));
    expect(div.textContent).toContain('No shared folders yet.');
  });
});

describe('the install dialog', () => {
  it('lists the offered shared folders ticked, and sends only those left ticked', async () => {
    api.get.mockResolvedValue({
      folders: [],
      shares: [],
      offered: [
        { name: 'Media', read_only: true, target: '/shares/Media' },
        { name: 'Downloads', read_only: false, target: '/shares/Downloads' },
      ],
    });
    const mount = document.createElement('div');
    const changed = vi.fn();
    await picker.renderShareFolders(mount, 'jellyfin', changed);
    expect(mount.hidden).toBe(false);
    expect(mount.querySelector('legend')?.textContent).toBe('Shared folders it gets');
    expect(mount.textContent).toContain('Read only · in the app at /shares/Media');
    expect(mount.textContent).toContain('Read and write · in the app at /shares/Downloads');
    expect(picker.offeredPicks(mount)).toEqual(['Media', 'Downloads']);
    const tick = /** @type {HTMLInputElement} */ (mount.querySelector('input[data-offered="Downloads"]'));
    tick.checked = false;
    tick.onchange?.(new Event('change'));
    expect(changed).toHaveBeenCalled();
    expect(picker.offeredPicks(mount)).toEqual(['Media']);
    expect(picker.offeredPicks(null)).toEqual([]);
  });
});

describe('an app’s page: Works on this Kiboto', () => {
  const JF = {
    id: 'jellyfin',
    name: 'Jellyfin',
    category: 'media',
    image: 'x/j',
    volumes: { config: '/config' },
    devices: ['/dev/dri:/dev/dri'],
  };
  const facts = (app, state) => {
    const div = document.createElement('div');
    div.innerHTML = String(page.appPageHtml(app, state));
    const cell = [...div.querySelectorAll('.aps-strip-cell')].find(
      (c) => c.querySelector('dt')?.textContent === 'Works on this Kiboto'
    );
    return [cell?.querySelector('.aps-strip-v')?.textContent, cell?.querySelector('.aps-strip-sub')?.textContent];
  };

  it('says the graphics chip speeds it up only when the app asks for one and this Kiboto has one', () => {
    expect(facts(JF, { gpu: true })).toEqual(['Yes', 'Your graphics chip speeds it up']);
    expect(facts(JF, { gpu: false })).toEqual(['Yes', undefined]);
    expect(facts({ ...JF, devices: [] }, { gpu: true })).toEqual(['Yes', undefined]);
    expect(page.wantsGpu({ stack_services: { worker: { devices: ['/dev/dri/renderD128'] } } })).toBe(true);
  });

  it('App Center reads it with the place new apps go to, once, for the app pages', async () => {
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    window._containersManagerInitialized = false;
    window.DockManager = DockManager;
    DockManager.windows = {};
    window.location.hash = '';
    cm._resetCwAutoRefreshForTesting();
    store._resetStoreForTesting();
    gets['/api/docker/catalog'] = gets['/api/docker/catalog?view=summary'] = { templates: [JF] };
    gets['/api/docker/app-center/settings'] = SETTINGS;
    cm.initContainersManager();
    cm.openContainersManager({ view: 'catalog' });
    await vi.waitFor(() => expect(document.querySelectorAll('#aps-cats .aps-cat').length).toBeGreaterThan(0));
    openRoute('#/apps/app/jellyfin');
    await vi.waitFor(() =>
      expect(document.querySelector('#aps-page-wrap .aps-strip')?.textContent).toContain(
        'Your graphics chip speeds it up'
      )
    );
    expect(document.querySelector('#aps-page-wrap .aps-before')?.textContent).toContain('Keeps its data on Apps (SSD)');
    cm.stopCwAutoRefresh();
  });
});
