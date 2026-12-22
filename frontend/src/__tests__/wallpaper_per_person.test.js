/** Each person picks their own wallpaper (3 Dec): the choice is a desktop setting that follows their
 *  account, their own pictures are theirs, and the admin's household choice is everyone's default. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../management-dom.js', () => ({ onManagementDom: () => {} }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showPromptToast: vi.fn(), showConfirmToast: vi.fn() }));

const { api } = await import('../api.js');
const { showToast, showPromptToast, showConfirmToast } = await import('../toast.js');
const { KibotoEventBus } = await import('../event-bus.js');
const { DESKTOP_KEYS, planDesktop } = await import('../account-desktop-prefs.js');
const W = await import('../components/wallpapers.js');
const P = await import('../components/wallpaper-pane.js');
const { BUILTIN_WALLPAPERS, presetWallpaperById, presetWallpaperUrl } =
  await import('../components/wallpaper-presets.js');

const VIEW = {
  files: ['lake.png', 'home.png'],
  active: 'home.png',
  household: 'home.png',
  version: 7,
  mine: ['cat.png'],
  mine_version: 9,
  can_manage: false,
  can_upload: true,
};
const lastToast = () => showToast.mock.calls.at(-1);
const layer = () => document.getElementById('desktop-wallpaper').style.backgroundImage;
const card = (choice) => document.querySelector(`.wallpaper-card[data-choice="${choice}"]`);

describe('per-person wallpaper', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.clearAllMocks();
    localStorage.clear();
    document.body.innerHTML = `
      <div id="desktop-wallpaper"></div>
      <span id="wallpaper-count-badge"></span>
      <div class="wallpaper-toolbar-actions"><button id="wallpaper-upload-btn"></button></div>
      <select id="wallpaper-select"></select>
      <div id="wallpaper-gallery-grid"></div>`;
  });

  it('the choice is a desktop setting kept with the account', () => {
    expect(DESKTOP_KEYS).toContain(W.CHOICE_KEY);
    // a browser that never had a choice uploads none: everyone starts on the household default
    const plan = planDesktop(
      {},
      { kiboto_active_wallpaper: 'home.png' },
      {
        owner: null,
        userId: 'u1',
        atLoad: {},
        pending: {},
      }
    );
    expect(plan.send).toEqual({});
  });

  it('resolves each kind of choice, and a missing picture is the household default', () => {
    expect(W.resolveWallpaper('', VIEW)).toEqual({
      url: '/api/wallpapers/download/home.png?v=7',
      name: 'home.png',
      own: false,
    });
    expect(W.resolveWallpaper('none', VIEW)).toBeNull();
    expect(W.resolveWallpaper('shared:lake.png', VIEW).url).toBe('/api/wallpapers/download/lake.png?v=7');
    expect(W.resolveWallpaper('mine:cat.png', VIEW)).toEqual({
      url: '/api/wallpapers/mine/cat.png?v=9',
      name: 'cat.png',
      own: true,
    });
    expect(W.resolveWallpaper('mine:gone.png', VIEW).name).toBe('home.png');
    expect(W.resolveWallpaper('shared:gone.png', VIEW).name).toBe('home.png');
    expect(W.resolveWallpaper('odd', { files: [], active: null })).toBeNull();
    expect(W.resolveWallpaper('', { active: 'a b.png' }).url).toBe('/api/wallpapers/download/a%20b.png');
    expect(W.resolveWallpaper('mine:x.png', { mine: ['x.png'] }).url).toBe('/api/wallpapers/mine/x.png');
  });

  it('loads and shows the person’s own picture, and remembers its address for the next page', async () => {
    localStorage.setItem(W.CHOICE_KEY, 'mine:cat.png');
    localStorage.setItem('kiboto_active_wallpaper', 'home.png');
    vi.spyOn(api, 'get').mockResolvedValue(VIEW);
    await W.loadWallpapers();
    expect(layer()).toContain('/api/wallpapers/mine/cat.png?v=9');
    expect(localStorage.getItem('kiboto_active_wallpaper_url')).toBe('/api/wallpapers/mine/cat.png?v=9');
    expect(localStorage.getItem('kiboto_active_wallpaper')).toBeNull(); // not a picture of the shared set
    expect(card('mine:cat.png').classList.contains('active')).toBe(true);
    W.setWallpaper(null);
    expect(localStorage.getItem('kiboto_active_wallpaper_url')).toBeNull();
  });

  it('draws the household default, the gradient, everyone’s pictures and the person’s own', () => {
    P.showWallpaperList(VIEW.files, VIEW.active, VIEW.version, VIEW);
    const choices = [...document.querySelectorAll('.wallpaper-card')].map((c) => c.getAttribute('data-choice'));
    const presetChoices = BUILTIN_WALLPAPERS.map((wp) => `preset:${wp.id}`);
    expect(choices).toEqual(['', 'none', ...presetChoices, 'shared:lake.png', 'shared:home.png', 'mine:cat.png']);
    expect(card('').classList.contains('active')).toBe(true); // nothing picked: the household default
    expect(card('').querySelector('img').getAttribute('src')).toBe('/api/wallpapers/thumb/home.png?v=7');
    expect(document.querySelector('.wallpaper-gallery-heading').textContent).toBe('Your own pictures');
    expect(card('mine:cat.png').querySelector('img').getAttribute('src')).toBe(
      '/api/wallpapers/mine/thumb/cat.png?v=9'
    );
    // not an admin: no buttons on everyone's pictures, no household badge, no "everyone's pictures" tick
    expect(card('shared:lake.png').querySelector('.wallpaper-action-btn')).toBeNull();
    expect(document.querySelector('.wallpaper-card-household-badge')).toBeNull();
    expect(document.getElementById('wallpaper-upload-shared-wrap')).toBeNull();
    expect(document.getElementById('wallpaper-select').value).toBe('home.png');
    expect(document.getElementById('wallpaper-count-badge').textContent).toBe('42 backgrounds');
  });

  it('a guest has no upload button', () => {
    P.showWallpaperList([], null, null, { can_upload: false });
    expect(document.getElementById('wallpaper-upload-btn').hidden).toBe(true);
    expect(card('').querySelector('.wallpaper-gradient-preview')).not.toBeNull();
  });

  it('clicking cards picks for the person, and "Household default" goes back', () => {
    const changed = vi.fn();
    KibotoEventBus.on('desktop-prefs:changed', changed);
    vi.spyOn(api, 'get').mockResolvedValue(VIEW);
    P.showWallpaperList(VIEW.files, VIEW.active, VIEW.version, VIEW);
    card('shared:lake.png').click();
    expect(localStorage.getItem(W.CHOICE_KEY)).toBe('shared:lake.png');
    expect(layer()).toContain('lake.png');
    expect(changed).toHaveBeenCalled(); // sent to the account
    card('mine:cat.png').querySelector('.wallpaper-card-pick').click(); // the card's own button (Enter, Space)
    expect(localStorage.getItem(W.CHOICE_KEY)).toBe('mine:cat.png');
    card('').click();
    expect(localStorage.getItem(W.CHOICE_KEY)).toBeNull();
    expect(lastToast()).toEqual(['Your desktop follows the household default again', 'info']);
    expect(layer()).toContain('home.png');
    expect(card('').classList.contains('active')).toBe(true);
    card('none').click();
    expect(layer()).toBe('');
  });

  it('gives each card a real button to use it, with the actions beside it, not inside it', () => {
    vi.spyOn(api, 'get').mockResolvedValue(VIEW);
    P.showWallpaperList(VIEW.files, VIEW.active, VIEW.version, { ...VIEW, can_manage: true });
    for (const c of document.querySelectorAll('.wallpaper-card')) {
      expect(c.getAttribute('role')).toBeNull();
      expect(c.querySelector('[role="button"]')).toBeNull();
      const pick = c.querySelector('button.wallpaper-card-pick');
      expect(pick.getAttribute('aria-label')).toBeTruthy();
      for (const action of c.querySelectorAll('.wallpaper-action-btn')) expect(pick.contains(action)).toBe(false);
    }
    expect(card('').querySelector('.wallpaper-card-pick').getAttribute('aria-pressed')).toBe(
      String(card('').classList.contains('active'))
    );
  });

  it('an admin sees the household badge; the household default is chosen in People, not in the own gallery', () => {
    const admin = { ...VIEW, can_manage: true };
    vi.spyOn(api, 'get').mockResolvedValue(admin);
    P.showWallpaperList(admin.files, admin.active, admin.version, admin);
    expect(card('shared:home.png').querySelector('.wallpaper-card-household-badge').textContent).toBe(
      'Household default'
    );
    expect(card('').getAttribute('title')).toContain('Everyone who has not picked');
    expect(document.getElementById('wallpaper-upload-shared-wrap').hidden).toBe(false);
    // setui-b: the household's choice left the person's own look
    expect(document.querySelector('.household-btn')).toBeNull();
    expect(card('shared:lake.png').querySelector('.rename-btn')).not.toBeNull();
    // with no household default, the theme gradient carries the badge
    P.showWallpaperList(admin.files, null, null, { ...admin, household: null, active: null });
    expect(card('none').querySelector('.wallpaper-card-household-badge')).not.toBeNull();
  });

  it('renaming or deleting an own picture goes to the own set, and the choice follows it', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(VIEW);
    const post = vi.spyOn(api, 'post').mockResolvedValue({ success: true, new_name: 'tom.png' });
    const del = vi.spyOn(api, 'delete').mockResolvedValue({ success: true });
    localStorage.setItem(W.CHOICE_KEY, 'mine:cat.png');
    P.showWallpaperList(VIEW.files, VIEW.active, VIEW.version, VIEW);
    card('mine:cat.png').querySelector('.rename-btn').click();
    await showPromptToast.mock.calls.at(-1)[3]('tom');
    expect(post).toHaveBeenCalledWith('/api/wallpapers/rename', { old_name: 'cat.png', new_name: 'tom', own: true });
    expect(localStorage.getItem(W.CHOICE_KEY)).toBe('mine:tom.png');

    card('mine:cat.png').querySelector('.delete-btn').click();
    localStorage.setItem(W.CHOICE_KEY, 'mine:cat.png');
    await showConfirmToast.mock.calls.at(-1)[2]();
    expect(del).toHaveBeenCalledWith('/api/wallpapers/cat.png?own=true');
    expect(localStorage.getItem(W.CHOICE_KEY)).toBeNull(); // back to the household default
  });

  it('an admin renames and deletes pictures of everyone’s set', async () => {
    const admin = { ...VIEW, can_manage: true };
    vi.spyOn(api, 'get').mockResolvedValue(admin);
    const post = vi.spyOn(api, 'post').mockResolvedValue({ success: true, new_name: 'sea.png' });
    const del = vi.spyOn(api, 'delete').mockResolvedValue({ success: true });
    P.showWallpaperList(admin.files, admin.active, admin.version, admin);
    card('shared:lake.png').querySelector('.rename-btn').click();
    await showPromptToast.mock.calls.at(-1)[3]('sea');
    expect(post).toHaveBeenCalledWith('/api/wallpapers/rename', { old_name: 'lake.png', new_name: 'sea' });
    card('shared:lake.png').querySelector('.delete-btn').click();
    await showConfirmToast.mock.calls.at(-1)[2]();
    expect(del).toHaveBeenCalledWith('/api/wallpapers/lake.png');
  });

  it('uploads go to the person’s own pictures unless an admin ticks everyone’s', async () => {
    const admin = { ...VIEW, can_manage: true };
    vi.spyOn(api, 'get').mockResolvedValue(admin);
    const post = vi.spyOn(api, 'post').mockResolvedValue({ success: true, filename: 'new.png' });
    P.showWallpaperList(admin.files, admin.active, admin.version, admin);
    document.getElementById('wallpaper-upload-shared').checked = true;
    await P.uploadAndApplyWallpaper(new File(['x'], 'new.png', { type: 'image/png' }));
    expect(post.mock.calls[0][1].own).toBe(false);
    expect(localStorage.getItem(W.CHOICE_KEY)).toBe('shared:new.png');
    await P.uploadAndApplyWallpaper(new File(['x'], 'new.png', { type: 'image/png' }), { shared: false });
    expect(post.mock.calls[1][1].own).toBe(true);
    expect(localStorage.getItem(W.CHOICE_KEY)).toBe('mine:new.png');
  });

  it('a choice that arrives from the account is shown', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue(VIEW);
    localStorage.setItem(W.CHOICE_KEY, 'shared:lake.png');
    KibotoEventBus.emit('desktop-prefs:applied', { keys: [W.CHOICE_KEY] });
    await vi.waitFor(() => expect(layer()).toContain('lake.png'));
    expect(get).toHaveBeenCalledWith('/api/wallpapers');
  });

  it('keeps the gallery, personal and household choices on the same file for every preset', () => {
    for (const wp of BUILTIN_WALLPAPERS) {
      const choice = 'preset:' + wp.id;
      const url = presetWallpaperUrl(wp.id);
      expect(W.resolveWallpaper(choice, VIEW).url).toBe(url);
      expect(W.resolveWallpaper('', { household: choice }).url).toBe(url);
    }
  });

  it('resolves, picks, filters and sets built-in preset wallpapers', async () => {
    expect(BUILTIN_WALLPAPERS).toHaveLength(37);
    expect(presetWallpaperById('scenic-alpine-lake')?.category).toBe('scenic');
    expect(presetWallpaperById('nope')).toBeNull();
    expect(presetWallpaperUrl('scenic-alpine-lake')).toBe('/wallpapers/scenic-alpine-lake.webp');
    expect(presetWallpaperUrl('nope')).toBe('');

    expect(W.resolveWallpaper('preset:scenic-alpine-lake', VIEW)).toEqual({
      url: '/wallpapers/scenic-alpine-lake.webp',
      name: 'scenic-alpine-lake',
      own: false,
      preset: true,
    });
    expect(W.resolveWallpaper('preset:unknown-id', VIEW).name).toBe('home.png');
    expect(W.resolveWallpaper('', { files: [], household: 'preset:black-starfield' })).toEqual({
      url: '/wallpapers/black-starfield.webp',
      name: 'black-starfield',
      own: false,
      preset: true,
    });

    P.showWallpaperList(VIEW.files, 'preset:neon-cyber-grid', null, {
      ...VIEW,
      household: 'preset:neon-cyber-grid',
      can_manage: true,
    });
    expect(card('').querySelector('img').getAttribute('src')).toBe('/wallpapers/neon-cyber-grid.svg');
    expect(card('preset:neon-cyber-grid').querySelector('.wallpaper-card-household-badge')).not.toBeNull();

    P.chooseWallpaper('preset:scenic-alpine-lake');
    expect(localStorage.getItem(W.CHOICE_KEY)).toBe('preset:scenic-alpine-lake');
    expect(layer()).toContain('/wallpapers/scenic-alpine-lake.webp');
    expect(localStorage.getItem('kiboto_active_wallpaper_url')).toBe('/wallpapers/scenic-alpine-lake.webp');
    expect(localStorage.getItem('kiboto_active_wallpaper')).toBeNull();
    expect(lastToast()[0]).toContain('Alpine lake');

    P.filterGalleryByCategory('scenic');
    expect(card('preset:scenic-alpine-lake').style.display).toBe('flex');
    expect(card('preset:neon-cyber-grid').style.display).toBe('none');
    expect(card('none').style.display).toBe('none');
    P.filterGalleryByCategory('gradient');
    expect(card('none').style.display).toBe('flex');
    expect(card('preset:gradient-lagoon-silk').style.display).toBe('flex');
    expect(card('').style.display).toBe('none');
    P.filterGalleryByCategory('oled');
    expect(card('preset:black-pure-oled').style.display).toBe('flex');
    P.filterGalleryByCategory('all');
    expect(card('preset:neon-cyber-grid').style.display).toBe('flex');

    const post = vi.spyOn(api, 'post').mockResolvedValue({ success: true });
    vi.spyOn(api, 'get').mockResolvedValue(VIEW);
    await P.setHouseholdDefault('preset:black-eclipse');
    expect(post).toHaveBeenCalledWith('/api/wallpapers/select', { filename: 'preset:black-eclipse' });
    expect(lastToast()[0]).toContain('Eclipse');
  });
});
