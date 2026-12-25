/**
 * later-security: Security's suggested fixes hand an app to App Center for its update. App Center opens and
 * asks the same question as the app's own Update button; only a yes runs the same safe update.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', async (orig) => ({
  ...(await orig()),
  showToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showConfirmToast: vi.fn(),
}));

const { api } = await import('../api.js');
const { showConfirmToast, showToast } = await import('../toast.js');
const { DockManager } = await import('../components/dock.js');
const cm = await import('../components/containers-manager.js');
const store = await import('../components/apps-store.js');

const containers = [{ id: 'bbbbbbbbbbbb', name: 'dozzle', image: 'amir20/dozzle', state: 'running', kiboto_app: true }];
const updates = {
  checked_at: 1765000000,
  updates_available_count: 1,
  containers: { dozzle: { name: 'dozzle', has_update: true, status: 'update_available' } },
};

beforeEach(() => {
  document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
  window._containersManagerInitialized = false;
  window.DockManager = DockManager;
  DockManager.windows = {};
  window.location.hash = '';
  cm._resetCwAutoRefreshForTesting();
  store._resetStoreForTesting();
  vi.mocked(showConfirmToast).mockReset();
  vi.mocked(showToast).mockReset();
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    const u = String(url);
    if (u === '/api/docker/catalog' || u === '/api/docker/catalog?view=summary') return { templates: [] };
    if (u.startsWith('/api/docker/containers')) return containers;
    if (u.startsWith('/api/docker/updates/status')) return updates;
    if (u.startsWith('/api/docker/status')) return { available: true, answering: true };
    if (u === '/api/docker/updates/policies') return { default: 'notify' };
    if (u === '/api/docker/apps/layout') throw new Error('no layout');
    return [];
  });
});

afterEach(() => {
  cm.stopCwAutoRefresh();
  vi.restoreAllMocks();
});

describe("an app's update asked for from Security", () => {
  it('asks first, like its own Update button, and updates only after a yes', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'updated' });
    cm.initContainersManager();
    cm.openContainersManager({ view: 'installed', update: 'dozzle' });
    await vi.waitFor(() => expect(showConfirmToast).toHaveBeenCalledTimes(1));
    const [title, , ok] = vi.mocked(showConfirmToast).mock.calls[0];
    expect(title).toBe('Update “dozzle”?');
    expect(post).not.toHaveBeenCalled();
    await /** @type {any} */ (ok)();
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/docker/containers/bbbbbbbbbbbb/update-image', {}));
  });

  it('asks again when App Center is open already, and says so for an app it does not list', async () => {
    cm.initContainersManager();
    cm.openContainersManager({ view: 'installed' });
    await vi.waitFor(() => expect(document.querySelector('[data-name="dozzle"], [data-app="dozzle"]')).not.toBeNull());
    cm.openContainersManager({ view: 'installed', update: 'dozzle' });
    await vi.waitFor(() => expect(showConfirmToast).toHaveBeenCalledTimes(1));
    cm.openContainersManager({ view: 'installed', update: 'gone-app' });
    expect(showToast).toHaveBeenCalledWith('Update failed: gone-app', 'error');
    expect(showConfirmToast).toHaveBeenCalledTimes(1);
  });
});
