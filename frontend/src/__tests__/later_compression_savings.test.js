// What compression saves (later-compression): a line on a pool's card in Settings › Storage, an item
// in the pool's details, and a line in a shared folder's Compression dialog when it is its own dataset.
import { describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn(), post: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showDangerConfirm: vi.fn() }));

const { savingsLine, savingsDetail, shareSavings } = await import('../components/pool-savings.js');
const { drawPools } = await import('../components/management/storage-home.js');
const { renderStructuredPoolsTopology } = await import('../components/chassis-visualizer.js');
const { compressionBody } = await import('../components/share-compression.js');

const GB = 1024 ** 3;
const pool = (over = {}) => ({
  id: 'tank',
  name: 'tank',
  pool_type: 'zfs_pool',
  fs_type: 'zfs',
  status: 'HEALTHY',
  total_bytes: 4000 * GB,
  used_bytes: 1000 * GB,
  free_bytes: 3000 * GB,
  used_pct: 25,
  members: [],
  compression: 'zstd',
  ...over,
});

describe('compression savings on a pool', () => {
  it('says what ZFS saves, with the ratio, and nothing while it saves nothing', () => {
    const p = pool({ compress_savings: { shown: true, ratio: 1.42, saved_bytes: 120 * GB, logical_bytes: 1120 * GB } });
    expect(savingsLine(p)).toBe('Compression saves 120 GB (1.4×)');
    expect(savingsDetail(p)).toBe('Compression saves 120 GB (1.4×)');
    const none = pool({ compress_savings: { shown: true, ratio: 1, saved_bytes: 0 } });
    expect(savingsLine(none)).toBe('');
    expect(savingsDetail(none)).toBe('Compression saves nothing yet');
    expect(savingsDetail({ ...none, compression: 'off' })).toBe('Compression: off');
  });

  it("says a btrfs pool's savings are not measured yet, and stays quiet where there is no compression", () => {
    const btrfs = pool({ fs_type: 'btrfs', compress_savings: { shown: false } });
    expect(savingsLine(btrfs)).toBe('');
    expect(savingsDetail(btrfs)).toBe('Compression savings: not measured yet'); // Measure savings: later_btrfs_measure
    expect(savingsDetail(pool({ fs_type: 'xfs' }))).toBe('');
    expect(savingsLine(pool({ fs_type: 'xfs' }))).toBe('');
  });

  it("puts the line on the pool's card in Settings › Storage only when there is a saving", () => {
    document.body.innerHTML = '<ul id="sth-pools"></ul>';
    drawPools(
      document,
      {
        pools: [
          pool({ compress_savings: { shown: true, ratio: 1.4, saved_bytes: 120 * GB } }),
          pool({ id: 'media', name: 'media', fs_type: 'btrfs', compress_savings: { shown: false } }),
        ],
      },
      {}
    );
    const lines = [...document.querySelectorAll('.sth-pool-saves')].map((e) => e.textContent);
    expect(lines).toEqual(['Compression saves 120 GB (1.4×)']);
  });

  it("adds the item to the pool's details", () => {
    document.body.innerHTML = '<div id="topo"></div>';
    const host = document.getElementById('topo');
    renderStructuredPoolsTopology(host, {
      is_observer_mode: false,
      pools: [
        pool({ compress_savings: { shown: true, ratio: 2, saved_bytes: 500 * GB } }),
        pool({ id: 'media', name: 'media', fs_type: 'btrfs', compress_savings: { shown: false } }),
        pool({ id: 'plain', name: 'plain', fs_type: 'xfs' }),
      ],
    });
    const items = [...host.querySelectorAll('.topo-pool-saves')].map((e) => e.textContent);
    expect(items).toEqual(['Compression saves 500 GB (2.0×)', 'Compression savings: not measured yet']);
  });
});

describe("compression savings of a shared folder's own dataset", () => {
  it('says what it saves on the drives in the Compression dialog', () => {
    expect(shareSavings({ saved_bytes: 3 * GB })).toBe('Saves 3 GB on the drives');
    expect(shareSavings({ saved_bytes: 0 })).toBe('');
    expect(shareSavings({})).toBe('');
    const body = compressionBody('media', {
      supported: true,
      value: 'zstd',
      choices: ['off', 'zstd'],
      ratio: 1.5,
      saved_bytes: 3 * GB,
    });
    expect(body.querySelector('.share-compress-saves')?.textContent).toBe('Saves 3 GB on the drives');
    const shared = compressionBody('media', { supported: true, value: 'zstd', choices: ['off', 'zstd'], ratio: 1.5 });
    expect(shared.querySelector('.share-compress-saves')).toBeNull();
  });
});
