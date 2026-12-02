import { describe, it, expect, vi, beforeEach } from 'vitest';

const apiMock = {
  get: vi.fn(),
};
vi.mock('../api.js', () => ({ api: apiMock }));

const SAMPLE_BUNDLES = [
  {
    id: 'replace_google_photos',
    title: 'Replace Google photos',
    summary: 'Automatic phone photo backup.',
    apps: ['immich'],
    recommended_share: 'Photos',
    uses_gpu: true,
    sso_apps: ['immich'],
    sso_ready: true,
    installed: false,
  },
  {
    id: 'home_cinema',
    title: 'Home cinema',
    summary: 'Stream movies with hardware transcoding.',
    apps: ['jellyfin'],
    recommended_share: 'Media',
    uses_gpu: true,
    sso_apps: ['jellyfin'],
    sso_ready: false,
    installed: true,
  },
  {
    id: 'private_drive',
    title: 'Private drive',
    summary: 'Sync documents across devices.',
    apps: ['nextcloud', 'syncthing'],
    recommended_share: 'Documents',
    uses_gpu: false,
    sso_apps: ['nextcloud'],
    sso_ready: false,
    installed: false,
  },
  {
    id: 'protect_home_pcs',
    title: 'Protect every home PC',
    summary: 'Time Machine + UrBackup.',
    apps: ['urbackup'],
    recommended_share: 'Backups',
    uses_gpu: false,
    sso_apps: [],
    sso_ready: false,
    installed: false,
  },
];

describe('Batch 4.1b (r568): Consumer outcome bundles hero strip', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="cw-catalog-bundles-strip" hidden></div>';
    apiMock.get.mockReset();
  });

  it('loads bundles from GET /api/docker/catalog/bundles and triggers onDeploy on click', async () => {
    apiMock.get.mockResolvedValueOnce({ bundles: SAMPLE_BUNDLES });
    const onDeploy = vi.fn();
    const mount = document.getElementById('cw-catalog-bundles-strip');
    const { loadConsumerBundles } = await import('../components/catalog-bundles.js');

    const ok = await loadConsumerBundles(mount, onDeploy);
    expect(ok).toBe(true);
    expect(apiMock.get).toHaveBeenCalledWith('/api/docker/catalog/bundles');
    expect(mount.hidden).toBe(false);
    expect(mount.dataset.hasBundles).toBe('1');
    expect(mount.querySelectorAll('.kb-bundle-card').length).toBe(4);
    expect(mount.textContent).toContain('One family sign-in ready');
    expect(mount.textContent).toContain('GPU accelerated');
    expect(mount.textContent).toContain('Installed');

    const immichBtn = /** @type {HTMLButtonElement} */ (mount.querySelector('[data-bundle-deploy="immich"]'));
    expect(immichBtn).toBeTruthy();
    immichBtn.click();
    expect(onDeploy).toHaveBeenCalledWith('immich');
  });

  it('hides strip cleanly on API failure or empty response', async () => {
    const mount = document.getElementById('cw-catalog-bundles-strip');
    const { loadConsumerBundles, consumerBundlesHtml } = await import('../components/catalog-bundles.js');
    expect(consumerBundlesHtml([])).toBe('');

    apiMock.get.mockRejectedValueOnce(new Error('offline'));
    const ok = await loadConsumerBundles(mount, vi.fn());
    expect(ok).toBe(false);
    expect(mount.hidden).toBe(true);
    expect(mount.dataset.hasBundles).toBe('0');
  });

  it('handles unknown bundle ids and missing optional fields gracefully', async () => {
    const mount = document.getElementById('cw-catalog-bundles-strip');
    const { renderConsumerBundles } = await import('../components/catalog-bundles.js');
    const ok = renderConsumerBundles(
      mount,
      [{ id: 'custom_pack', title: 'Custom Pack', summary: 'Extra', apps: [] }],
      vi.fn()
    );
    expect(ok).toBe(true);
    expect(mount.textContent).toContain('Custom Pack');
    expect(mount.querySelector('[data-bundle-deploy]')).toBeNull();
  });
});
