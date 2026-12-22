// smallfix-2: a helper's desktop, dock, Start and phone tabs leave out what the server refuses helpers
// (anyone's files, photos, videos, notes, calendars, contacts, Kib, other boxes), and the replacement
// guide's swap step says how long from the swap until the pool has every copy again, worked out only
// from the pool's own last rebuild or full check.
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, auth: { getToken: () => 't', getUser: () => null } };
});
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/chassis-visualizer.js', () => ({ triggerLocateDisk: vi.fn(async () => {}) }));

const access = await import('../route-access.js');
const rg = await import('../components/drive-replace-guide.js');

const HELPER = {
  id: 'h1',
  role_id: 'helper',
  scopes: ['system:view', 'hardware:read', 'logs:read', 'audit:read', 'storage:read', 'containers:read'],
};
// the same rights under another name: only the helper role is left out of these places
const VIEWER = { ...HELPER, id: 'v1', role_id: 'auditor' };
const PERSON = { id: 'p1', role_id: 'share_user', scopes: ['shares:read', 'shares:user_write', 'system:view'] };

describe('what a helper is shown', () => {
  it('leaves out every place the server refuses helpers, and only for helpers', () => {
    for (const place of [
      'files',
      'bin',
      'photos',
      'videos',
      'editor',
      'versions',
      'duplicates',
      'transfers',
      'notes',
      'contacts',
      'calendar',
      'ask',
      'boxes',
      'drives/damaged',
    ]) {
      expect(access.canOpen(place, HELPER), place).toBe(false);
      // Free up space also needs a right to move copies to the Bin, which neither holds
      if (place !== 'duplicates') expect(access.canOpen(place, VIEWER), place).toBe(true);
    }
    expect(access.canOpen('files', PERSON)).toBe(true);
    expect(access.canOpen('photos', PERSON)).toBe(true);
    // what a helper is there for stays: status, drives, apps, settings pages
    for (const place of ['drives', 'storage', 'apps', 'hardware', 'performance', 'monitor', 'power']) {
      expect(access.canOpen(place, HELPER), place).toBe(true);
    }
  });

  it('hides the desktop’s Files and Trash icons for a helper, as Photos and Videos', () => {
    const page = readFileSync(path.resolve(__dirname, '../../index.html'), 'utf8');
    const icons = document.createElement('div');
    icons.innerHTML = page.slice(page.indexOf('<div class="desktop-icons-container" id="desktop-icons-container"'));
    for (const id of ['fm-desktop-icon', 'rb-desktop-icon']) {
      expect(icons.querySelector(`#${id}`)?.getAttribute('data-route'), id).toBe('files');
    }
    access.hideUnusable(icons, HELPER);
    const hidden = (id) => icons.querySelector(`#${id}`)?.hasAttribute('hidden');
    expect(
      ['fm-desktop-icon', 'rb-desktop-icon', 'photos-desktop-icon', 'videos-desktop-icon', 'notes-desktop-icon'].map(
        hidden
      )
    ).toEqual([true, true, true, true, true]);
    expect(hidden('dh-desktop-icon')).toBe(false);
    access.hideUnusable(icons, PERSON);
    expect(['fm-desktop-icon', 'rb-desktop-icon', 'photos-desktop-icon'].map(hidden)).toEqual([false, false, false]);
  });

  it('pins neither Photos nor Videos in a helper’s dock', async () => {
    const { DockManager } = await import('../components/dock/dock-manager.js');
    const pinApp = vi.spyOn(DockManager, 'pinApp').mockImplementation(() => {});
    await import('../components/dock/apps.js');
    const { KibotoEventBus } = await import('../event-bus.js');
    const pins = (id) => pinApp.mock.calls.filter(([x]) => x === id).length;
    localStorage.removeItem('kiboto_photos_offered_v1');
    localStorage.removeItem('kiboto_videos_offered_v1');
    KibotoEventBus.emit('session:user', HELPER);
    expect([pins('photos'), pins('videos')]).toEqual([0, 0]);
    KibotoEventBus.emit('session:user', PERSON);
    expect([pins('photos'), pins('videos')]).toEqual([1, 1]);
    pinApp.mockRestore();
  });
});

const AT = Date.UTC(2026, 11, 14, 12) / 1000;
const GUIDE = {
  dev: 'sdb',
  model: 'Tired 8T',
  serial: 'OLD1',
  size_bytes: 8e12,
  verdict: 'soon',
  bay: { kind: 'bay', slot: 2, label: '' },
  pool: { id: 'tank', name: 'Tank' },
  replaceable: true,
  managed: true,
  redundancy: { key: 'one_left', can_lose: 1 },
  others: [{ dev: 'sda', verdict: 'ok', bay: { kind: 'bay', slot: 1, label: '' } }],
  spares: [],
  checked_at: AT,
  take_out: { how: 'hot_swap', host_says: true },
  swap: {
    low_s: 32000,
    high_s: 50000,
    bytes: 4e12,
    basis: 'pool_rebuild',
    took_s: 22200,
    done_bytes: 2.2e12,
    at: AT,
  },
};
GUIDE.rebuild = GUIDE.swap;

describe('the replacement guide’s swap time', () => {
  afterEach(() => vi.useRealTimers());

  it('says how long the last rebuild or full check took', () => {
    expect(rg.tookSaid(22200)).toBe('6 h 10 min');
    expect(rg.tookSaid(1800)).toBe('0 h 30 min');
    expect(rg.tookSaid(0)).toBe('0 h 1 min');
  });

  it('says the swap time and what it is worked out from', () => {
    expect(rg.swapSaid(GUIDE)).toBe(
      'From the swap until the pool has every copy again: about 9–14 h. Worked out from the pool’s own last rebuild on Dec 14: 2.2 TB in 6 h 10 min.'
    );
    const check = { ...GUIDE.swap, basis: 'pool_check', done_bytes: null, took_s: 30000 };
    expect(rg.swapSaid({ ...GUIDE, swap: check })).toBe(
      'From the swap until the pool has every copy again: about 9–14 h. Worked out from the pool’s own last full check on Dec 14, which took 8 h 20 min.'
    );
    expect(rg.swapSaid({ ...GUIDE, swap: null })).toBe(''); // no record of the pool's own: no guess
    expect(rg.swapSaid(null)).toBe('');
  });

  it('says what the rebuild time comes from when it is the pool’s own record', () => {
    expect(rg.rebuildSaid(GUIDE)).toBe(
      'The rebuild takes about 9–14 h. From the 4 TB it copies and how fast the pool’s own last rebuild went.'
    );
    expect(rg.rebuildSaid({ ...GUIDE, rebuild: { ...GUIDE.swap, basis: 'pool_check' } })).toContain(
      'how long the pool’s own last full check took'
    );
  });

  it('puts the swap time on the swap step, and leaves it out without one', () => {
    const box = document.createElement('div');
    box.innerHTML = String(rg.bodyHtml(GUIDE, null, 4));
    const swap = box.querySelector('[data-rg-key="swap"]');
    expect(swap.querySelector('[data-rg-swap-time]').textContent).toContain('about 9–14 h');
    expect(swap.querySelector('.rg-take-out')).not.toBeNull();
    box.innerHTML = String(rg.bodyHtml({ ...GUIDE, replaceable: false }, null, 4));
    expect(box.querySelector('[data-rg-key="swap"] [data-rg-swap-time]')).not.toBeNull();
    box.innerHTML = String(rg.bodyHtml({ ...GUIDE, swap: null }, null, 4));
    expect(box.querySelector('[data-rg-swap-time]')).toBeNull();
  });
});
