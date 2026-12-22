import { it, expect, vi, afterEach } from 'vitest';
import { showWallpaperList } from '../components/wallpaper-pane.js';
import { setCurrentUser } from '../components/session.js';
import { applyDesktopTheme } from '../components/desktop-theme.js';
import { loadLook, DEFAULT_LOOK } from '../look.js';
import { readChoice, storeChoice, applyWallpaperReadability } from '../components/wallpapers.js';
import { _resetDesktopSync, OWNER_KEY } from '../account-desktop-prefs.js';
vi.mock('../api.js', async (original) => ({ ...(await original()), api: { get: vi.fn(async () => ({})) } }));
afterEach(() => {
  setCurrentUser(null);
  _resetDesktopSync();
  localStorage.clear();
  vi.unstubAllGlobals();
});
it.each([true, false])(
  'a second person never adopts another account’s look or picture (sign-out %s)',
  async (signOut) => {
    const fetch = vi.fn().mockResolvedValue({ ok: true, status: 200 });
    vi.stubGlobal('fetch', fetch);
    setCurrentUser({ id: 'one', username: 'one', preferences: {} });
    storeChoice('preset:scenic-collection-iris');
    applyDesktopTheme('fern');
    applyWallpaperReadability(21, 3);
    if (signOut) {
      localStorage.removeItem(OWNER_KEY);
      setCurrentUser(null);
    }
    document.body.innerHTML = '<div id="wallpaper-gallery-grid"></div><select id="wallpaper-select"></select>';
    showWallpaperList(['shared-one.png'], 'shared-one.png', 1, { mine: ['private-one.png'] });
    expect(document.querySelector('[data-choice="mine:private-one.png"]')).toBeTruthy();
    fetch.mockClear();
    setCurrentUser({ id: 'two', username: 'two', preferences: {} });
    expect(document.querySelector('[data-choice="mine:private-one.png"]')).toBeNull();
    expect(document.getElementById('wallpaper-select').textContent).not.toContain('shared-one.png');
    expect(localStorage.getItem(OWNER_KEY)).toBe('two');
    expect(loadLook()).toEqual(DEFAULT_LOOK);
    expect(document.body.classList.contains('kb-collection')).toBe(false);
    expect(readChoice()).toBe('');
    expect(localStorage.getItem('kiboto_wallpaper_dim')).toBeNull();
    expect(localStorage.getItem('kiboto_wallpaper_blur')).toBeNull();
    expect(
      fetch.mock.calls.filter(([url, opts]) => url === '/api/auth/me/preferences' && opts?.method === 'PUT')
    ).toEqual([]);
  }
);
