import { describe, it, expect, vi } from 'vitest';

vi.mock('../components/share-activity.js', () => ({ openShareActivity: vi.fn() }));

import { fetchAndRenderNetworkShares } from '../components/chassis-visualizer.js';
import { openShareActivity } from '../components/share-activity.js';
import { api } from '../api.js';

describe('the Activity button on a share card (Activity, part B)', () => {
  it('opens the share activity dialog for that share, also where the host runs the shares', async () => {
    const spy = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/storage/shares') {
        return {
          platform: 'unraid',
          is_observer_mode: true,
          shares: [{ name: 'photos', mountpoint: '/mnt/user/photos', security: 'private', used_pct: 1 }],
        };
      }
      if (url === '/api/storage/platform') return { platform: 'unraid', capabilities: { is_observer_mode: true } };
      return {};
    });
    const container = document.createElement('div');
    document.body.appendChild(container);
    await fetchAndRenderNetworkShares(container);
    const btn = container.querySelector('.btn-share-activity');
    expect(btn.textContent.trim()).toBe('Activity');
    btn.click();
    await vi.waitFor(() => expect(openShareActivity).toHaveBeenCalledWith('photos'));
    spy.mockRestore();
    container.remove();
  });
});
