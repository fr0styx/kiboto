/** Where Photos opens from: the dock (offered once to everyone but guests) and File Explorer's sidebar. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn().mockResolvedValue({ roots: [], pools: [], remotes: [], special: [] }), post: vi.fn() },
  auth: { getToken: () => 'test-token' },
  ApiError: class ApiError extends Error {},
}));
const openPhotos = vi.fn();
vi.mock('../components/photos-app/photos-app.js', () => ({ openPhotos }));
vi.mock('../components/dock/dock-manager.js', () => ({
  DockManager: { windows: {}, register: vi.fn(), restore: vi.fn(), pinApp: vi.fn() },
}));

const { KNOWN_APPS } = await import('../components/dock/apps.js');
const { DockManager } = await import('../components/dock/dock-manager.js');
const { KibotoEventBus } = await import('../event-bus.js');
const { FmSidebarTree } = await import('../components/file-manager-helpers.js');

beforeEach(() => {
  localStorage.clear();
  openPhotos.mockClear();
  vi.mocked(DockManager.pinApp).mockClear();
});

describe('Photos in the dock', () => {
  it('is a known app that opens the Photos window', async () => {
    expect(KNOWN_APPS.photos.icon).toBe('#i-camera');
    expect(KNOWN_APPS.photos.getTitle()).toBe('Photos');
    await KNOWN_APPS.photos.launch({ view: 'map' });
    expect(openPhotos).toHaveBeenCalledWith({ view: 'map' });
    await KNOWN_APPS.photos.launch(null);
    expect(openPhotos).toHaveBeenLastCalledWith({});
  });

  it('is put in the dock once, and never for a guest', () => {
    KibotoEventBus.emit('session:user', { username: 'gus', role_id: 'guest' });
    KibotoEventBus.emit('session:user', null);
    expect(DockManager.pinApp).not.toHaveBeenCalledWith('photos');
    KibotoEventBus.emit('session:user', { username: 'ann', role_id: 'admin' });
    expect(DockManager.pinApp).toHaveBeenCalledWith('photos');
    vi.mocked(DockManager.pinApp).mockClear();
    KibotoEventBus.emit('session:user', { username: 'ann', role_id: 'admin' });
    expect(DockManager.pinApp).not.toHaveBeenCalledWith('photos');
  });
});

describe('Photos in File Explorer', () => {
  it('has a sidebar entry that opens the app', async () => {
    document.body.innerHTML = '<div id="tree"><div class="fm-tree-scroll"></div></div>';
    const tree = new FmSidebarTree({ currentPath: '/', loadPath: vi.fn() }, document.getElementById('tree'));
    tree.render();
    const item = document.querySelector('[data-photos-app]');
    expect(item?.textContent).toContain('Photos');
    item.click();
    await vi.waitFor(() => expect(openPhotos).toHaveBeenCalled()); // the app loads lazily
  });
});
