// A10: Debian's point releases on the Updates card.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { debianLines, renderHostSetCard } from '../components/host-set-card.js';

const BASE = { managed: true, packages: [], move: [], security: { on: true } };

describe("Debian's other updates", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('says how many are waiting, what happened last, and that a restart is left to you', () => {
    expect(debianLines(null)).toEqual([]);
    expect(debianLines({ managed: false })).toEqual([]);
    expect(debianLines({ managed: true, count: 0 })[0]).toContain('Nothing from Debian is waiting');
    const lines = debianLines({
      managed: true,
      count: 3,
      restart_needed: true,
      last: { result: 'failed', error: 'dpkg was interrupted' },
    });
    expect(lines[0]).toContain('3 updates');
    expect(lines.join(' ')).toContain('dpkg was interrupted');
    expect(lines.join(' ')).toContain('Kiboto does not restart the machine');
    expect(debianLines({ managed: true, count: 2, running: true })[0]).toContain("Installing Debian's updates");
    expect(debianLines({ managed: true, count: 0, error: 'E: broken' })[0]).toContain('E: broken');
    expect(debianLines({ managed: true, count: 2, removes: ['old-lib'] })[1]).toContain('old-lib');
  });

  it('offers Install them only when something waits and nothing runs; the server asks first', async () => {
    const mount = document.createElement('div');
    document.body.append(mount);
    await renderHostSetCard(mount, { ...BASE, debian: { managed: true, count: 0 } });
    expect(mount.querySelector('#hset-debian-install')).toBeNull();
    await renderHostSetCard(mount, { ...BASE, debian: { managed: true, count: 2, running: true } });
    expect(mount.querySelector('#hset-debian-install')).toBeNull();
    const post = vi
      .spyOn(api, 'post')
      .mockResolvedValue({ ...BASE, debian: { managed: true, count: 2, running: true } });
    await renderHostSetCard(mount, { ...BASE, debian: { managed: true, count: 2 } });
    mount.querySelector('#hset-debian-install').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(post).toHaveBeenCalledWith('/api/system/host-set/debian', {});
    expect(mount.querySelector('#hset-debian').textContent).toContain("Installing Debian's updates");
  });
});
