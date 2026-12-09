// E7: an app added from a link can be taken out of the catalog from its page in App Center (appui-a:
// no longer a link on its card); its card goes and a message says an installed copy keeps running.
// A refusal is shown and the card stays.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
}));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { initContainersManager, openContainersManager, _resetCwAutoRefreshForTesting } =
  await import('../components/containers-manager.js');
const { _resetStoreForTesting } = await import('../components/apps-store.js');

const APPS = [
  { id: 'sideload_web_1', name: 'Web', source_id: 'sideload', source_name: 'Sideloaded', category: 'utilities' },
  { id: 'jellyfin', name: 'Jellyfin', source_id: 'builtin', category: 'media' },
];

const pageOf = async (id) => {
  openContainersManager({ view: 'app', id });
  await vi.waitFor(() =>
    expect(document.querySelector(`#aps-page-wrap .aps-page[data-app-id="${id}"]`)).not.toBeNull()
  );
  return /** @type {HTMLElement} */ (document.getElementById('aps-page-wrap'));
};

describe('removing an app added from a link (E7)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    _resetCwAutoRefreshForTesting();
    _resetStoreForTesting();
    document.body.innerHTML = '';
    window._containersManagerInitialized = false;
    api.get.mockImplementation(async (url) => (String(url) === '/api/docker/catalog' ? { templates: APPS } : []));
    initContainersManager();
  });

  it('takes the card away and says an installed copy keeps running', async () => {
    expect((await pageOf('jellyfin')).querySelector('.catalog-remove-link')).toBeNull(); // Kiboto's own: stays
    const page = await pageOf('sideload_web_1');
    api.delete.mockResolvedValue({ removed: true });
    /** @type {HTMLElement} */ (page.querySelector('.catalog-remove-link')).click();
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/docker/catalog/sideload/sideload_web_1'));
    const list = /** @type {HTMLElement} */ (document.getElementById('aps-results'));
    await vi.waitFor(() => expect(page.hidden).toBe(true)); // back to the list
    expect(list.querySelector('[data-app-id="sideload_web_1"]')).toBeNull();
    expect(list.querySelector('[data-app-id="jellyfin"]')).not.toBeNull();
    expect(showToast).toHaveBeenCalledWith('Taken out of the catalog. An installed copy keeps running.', 'success');
  });

  it('shows a refusal and keeps the card', async () => {
    const page = await pageOf('sideload_web_1');
    api.delete.mockRejectedValue(new Error('That app was not added from a link.'));
    /** @type {HTMLElement} */ (page.querySelector('.catalog-remove-link')).click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('That app was not added from a link.', 'error'));
    expect(page.querySelector('.aps-page[data-app-id="sideload_web_1"]')).not.toBeNull();
  });
});
