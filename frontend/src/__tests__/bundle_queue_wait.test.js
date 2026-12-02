// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(async () => ({
      folders: [{ key: 'photos', label: 'Photos' }],
      shares: [{ name: 'Backups' }, { name: 'Photos' }],
    })),
  },
}));

afterEach(() => {
  document.body.innerHTML = '';
  vi.useRealTimers();
});

describe('a starter pack installs its apps one after another', () => {
  it('waits while the app before is still installing in the dock, then opens the next', async () => {
    vi.useFakeTimers();
    const { deployWindowFree } = await import('../components/catalog-bundles.js');
    const modal = /** @type {any} */ (document.createElement('div'));
    modal.id = 'app-deploy-modal-overlay';
    modal.className = 'window-minimized'; // minimised to the dock: not .open
    modal.style.display = 'none';
    modal._isDeploying = true;
    document.body.append(modal);
    let free = null;
    deployWindowFree({ pollMs: 100 }).then((v) => (free = v));
    await vi.advanceTimersByTimeAsync(1000);
    expect(free).toBe(null);
    modal._isDeploying = false;
    await vi.advanceTimersByTimeAsync(200);
    expect(free).toBe(true);
  });

  it('gives up instead of taking the window of an install that never ends', async () => {
    vi.useFakeTimers();
    const { deployWindowFree } = await import('../components/catalog-bundles.js');
    const modal = /** @type {any} */ (document.createElement('div'));
    modal.id = 'app-deploy-modal-overlay';
    modal._isDeploying = true;
    document.body.append(modal);
    const p = deployWindowFree({ pollMs: 100, limitMs: 1000 });
    await vi.advanceTimersByTimeAsync(1500);
    await expect(p).resolves.toBe(false);
  });

  it("picks the folder the pack made for the app's files", async () => {
    const { renderShareFolders } = await import('../components/share-folder-picker.js');
    const mount = document.createElement('div');
    await renderShareFolders(mount, 'immich', null, 'Photos');
    expect(/** @type {HTMLSelectElement} */ (mount.querySelector('#adm-share-photos')).value).toBe('Photos');
    await renderShareFolders(mount, 'immich', null, 'Gone');
    expect(/** @type {HTMLSelectElement} */ (mount.querySelector('#adm-share-photos')).value).toBe('');
  });
});
