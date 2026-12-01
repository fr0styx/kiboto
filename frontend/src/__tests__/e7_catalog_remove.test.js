// E7: an app added from a link can be taken out of the catalog from its card; the card goes and a
// message says an installed copy keeps running. A refusal is shown and the card stays.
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
const { loadCwCatalogData } = await import('../components/containers-manager.js');

const APPS = [
  { id: 'sideload_web_1', name: 'Web', source_id: 'sideload', source_name: 'Sideloaded', category: 'utilities' },
  { id: 'jellyfin', name: 'Jellyfin', source_id: 'builtin', category: 'media' },
];

describe('removing an app added from a link (E7)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div class="cw-catalog-filter-pills"></div><div id="cw-catalog-grid"></div>';
    api.get.mockResolvedValue({ templates: APPS });
  });

  it('takes the card away and says an installed copy keeps running', async () => {
    await loadCwCatalogData();
    const grid = document.getElementById('cw-catalog-grid');
    expect(grid.querySelectorAll('.catalog-remove-link')).toHaveLength(1); // only the one from a link
    api.delete.mockResolvedValue({ removed: true });
    /** @type {HTMLElement} */ (grid.querySelector('.catalog-remove-link')).click();
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/docker/catalog/sideload/sideload_web_1'));
    await vi.waitFor(() => expect(grid.querySelector('[data-app-id="sideload_web_1"]')).toBeNull());
    expect(grid.querySelector('[data-app-id="jellyfin"]')).not.toBeNull();
    expect(showToast).toHaveBeenCalledWith('Taken out of the catalog. An installed copy keeps running.', 'success');
  });

  it('shows a refusal and keeps the card', async () => {
    await loadCwCatalogData();
    const grid = document.getElementById('cw-catalog-grid');
    api.delete.mockRejectedValue(new Error('That app was not added from a link.'));
    /** @type {HTMLElement} */ (grid.querySelector('.catalog-remove-link')).click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('That app was not added from a link.', 'error'));
    expect(grid.querySelector('[data-app-id="sideload_web_1"]')).not.toBeNull();
  });
});
