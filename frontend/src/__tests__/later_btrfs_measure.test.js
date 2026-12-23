// Measure savings on a btrfs pool (later-compression): the item in the pool's details, an administrator's
// Measure savings that asks first, the measurement under way with Cancel, and the result kept with its date.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn(), post: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showDangerConfirm: vi.fn() }));

const { api } = await import('../api.js');
const { showConfirmToast, showToast } = await import('../toast.js');
const { savingsHtml, measuredText } = await import('../components/pool-savings.js');
const measure = await import('../components/pool-savings-measure.js');
const { renderStructuredPoolsTopology } = await import('../components/chassis-visualizer.js');

const GB = 1024 ** 3;
const AT = Date.UTC(2026, 11, 3, 12) / 1000;
const btrfs = (savings) => ({
  id: 'media',
  name: 'Media',
  pool_type: 'btrfs_raid',
  fs_type: 'btrfs',
  status: 'HEALTHY',
  total_bytes: 2000 * GB,
  used_bytes: 400 * GB,
  free_bytes: 1600 * GB,
  used_pct: 20,
  members: [],
  compression: 'zstd:3',
  compress_savings: { shown: false, can_measure: true, ...savings },
});
const draw = (savings) => {
  document.body.innerHTML = savingsHtml(btrfs(savings));
  return /** @type {HTMLElement} */ (document.querySelector('.pool-measure'));
};
const admin = () => (/** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] });

beforeEach(() => {
  vi.mocked(api.get).mockReset();
  vi.mocked(api.post).mockReset();
  vi.mocked(showConfirmToast).mockReset();
  vi.mocked(showToast).mockReset();
});
afterEach(() => {
  measure.stop();
  delete (/** @type {any} */ (globalThis).kibotoUser);
  document.body.innerHTML = '';
});

describe("a btrfs pool's savings item", () => {
  it('offers Measure savings to an administrator only, and says when it was never measured', () => {
    let item = draw({});
    expect(item.querySelector('.pool-measure-text')?.textContent).toBe('Compression savings: not measured yet');
    expect(item.querySelector('button')).toBeNull(); // who is signed in is not known yet
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['storage:read'] };
    expect(draw({}).querySelector('button')).toBeNull();
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['storage:*'] };
    item = draw({});
    const btn = /** @type {HTMLButtonElement} */ (item.querySelector('.btn-pool-measure'));
    expect(btn.textContent).toBe('Measure savings');
    expect(btn.dataset.poolId).toBe('media');
    expect(btn.dataset.poolName).toBe('Media');
    expect(item.querySelector('.jobs-bar')).toBeNull();
  });

  it("explains that a pool the container can't see is measured on Kiboto OS only, with no button", () => {
    admin();
    const item = draw({ can_measure: false });
    expect(item.textContent).toBe('Compression savings can be measured on Kiboto OS only');
    expect(item.querySelector('button')).toBeNull();
  });

  it('shows a measurement under way with a bar and Cancel', () => {
    admin();
    const item = draw({ measuring: { since: AT, job: 'job:1' } });
    expect(item.querySelector('.pool-measure-text')?.textContent).toMatch(
      /^Measuring what compression saves \(started .+\)$/
    );
    const bar = item.querySelector('.jobs-bar[role="progressbar"]');
    expect(bar?.querySelector('.jobs-bar-fill.is-indeterminate')).not.toBeNull();
    expect(bar?.getAttribute('aria-label')).toMatch(/^Measuring/);
    expect(item.querySelector('.btn-pool-measure-cancel')?.textContent).toBe('Cancel');
    expect(item.querySelector('.btn-pool-measure')).toBeNull();
  });

  it('keeps the result with its date, and offers to measure again', () => {
    admin();
    const measured = { at: AT, disk_bytes: 100 * GB, uncompressed_bytes: 140 * GB, ratio: 1.4 };
    const item = draw({ measured });
    expect(item.querySelector('.pool-measure-text')?.textContent).toMatch(
      /^Measured (3 Dec|Dec 3): compression saves 40 GB \(1\.4×\)$/
    );
    expect(item.querySelector('.btn-pool-measure')?.textContent).toBe('Measure again');
    expect(measuredText({ measured: { ...measured, uncompressed_bytes: 100 * GB, ratio: 1 } })).toMatch(
      /compression saves nothing$/
    );
  });

  it('says in the warning colour why the last measurement did not finish', () => {
    admin();
    const item = draw({ failed: { at: AT, error: 'compsize could not measure this pool (exit 1).' } });
    expect(item.querySelector('.pool-measure-failed')?.textContent).toBe(
      'The last measurement did not finish: compsize could not measure this pool (exit 1).'
    );
    expect(item.querySelector('.btn-pool-measure')).not.toBeNull();
  });

  it('leaves a ZFS pool as it was', () => {
    const zfs = { ...btrfs({}), fs_type: 'zfs', compress_savings: { shown: true, ratio: 1.4, saved_bytes: 120 * GB } };
    expect(savingsHtml(zfs)).toBe('<div class="topo-pool-saves">Compression saves 120 GB (1.4×)</div>');
    expect(savingsHtml({ ...zfs, compress_savings: undefined })).toBe('');
  });
});

describe('Measure savings', () => {
  it('asks first, starts it, and shows it under way', async () => {
    admin();
    const m = measure.withDrawing(savingsHtml);
    const btn = /** @type {HTMLElement} */ (draw({}).querySelector('.btn-pool-measure'));
    m.onClick(btn);
    expect(api.post).not.toHaveBeenCalled(); // nothing before the person agrees
    const [title, msg, onConfirm, , options] = vi.mocked(showConfirmToast).mock.calls[0];
    expect(title).toBe('Measure savings on “Media”');
    expect(msg).toBe('This reads every file on the pool. It can take a long time and wakes sleeping drives.');
    expect(options).toEqual({ okText: 'Measure savings' });
    vi.mocked(api.post).mockResolvedValue({ can_measure: true, measuring: { since: AT, job: 'job:1' } });
    await onConfirm();
    expect(api.post).toHaveBeenCalledWith('/api/storage/pools/media/compress-savings/measure', {});
    expect(document.querySelector('.pool-measure .jobs-bar')).not.toBeNull();
    expect(document.querySelector('.btn-pool-measure-cancel')).not.toBeNull();
    expect(showToast).toHaveBeenCalledWith('Measuring “Media”. The result shows here when it is done.', 'info');
  });

  it('says why it was not started', async () => {
    admin();
    const m = measure.withDrawing(savingsHtml);
    m.onClick(/** @type {HTMLElement} */ (draw({}).querySelector('.btn-pool-measure')));
    vi.mocked(api.post).mockRejectedValue(new Error('This pool is being measured already.'));
    await vi.mocked(showConfirmToast).mock.calls[0][2]();
    expect(showToast).toHaveBeenCalledWith(
      'The measurement of “Media” was not started: This pool is being measured already.',
      'error'
    );
  });

  it('Cancel stops it, and the item follows the server until it has ended', async () => {
    vi.useFakeTimers();
    try {
      admin();
      const m = measure.withDrawing(savingsHtml);
      draw({ measuring: { since: AT, job: 'job:1' } });
      vi.mocked(api.post).mockResolvedValue({ can_measure: true, measuring: { since: AT, job: 'job:1' } });
      m.onClick(/** @type {HTMLElement} */ (document.querySelector('.btn-pool-measure-cancel')));
      await vi.waitFor(() =>
        expect(api.post).toHaveBeenCalledWith('/api/storage/pools/media/compress-savings/cancel', {})
      );
      const kept = { at: AT, disk_bytes: 1 * GB, uncompressed_bytes: 2 * GB, ratio: 2 };
      vi.mocked(api.get).mockResolvedValue({ can_measure: true, measured: kept });
      await vi.advanceTimersByTimeAsync(5000);
      expect(api.get).toHaveBeenCalledWith('/api/storage/pools/media/compress-savings');
      expect(document.querySelector('.pool-measure .jobs-bar')).toBeNull();
      expect(document.querySelector('.btn-pool-measure')?.textContent).toBe('Measure again');
      await vi.advanceTimersByTimeAsync(10000);
      expect(api.get).toHaveBeenCalledTimes(1); // it has ended: no more asking
    } finally {
      vi.useRealTimers();
    }
  });

  it("says why Cancel didn't work", async () => {
    admin();
    const m = measure.withDrawing(savingsHtml);
    draw({ measuring: { since: AT, job: 'job:1' } });
    vi.mocked(api.post).mockRejectedValue(new Error('No measurement of this pool is running.'));
    m.onClick(/** @type {HTMLElement} */ (document.querySelector('.btn-pool-measure-cancel')));
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith(
        'The measurement of “Media” was not stopped: No measurement of this pool is running.',
        'error'
      )
    );
  });

  it('follows a measurement that was under way when the page was drawn, from the pool details', async () => {
    vi.useFakeTimers();
    try {
      admin();
      document.body.innerHTML = '<div id="topo"></div>';
      const host = /** @type {HTMLElement} */ (document.getElementById('topo'));
      vi.mocked(api.get).mockResolvedValue({ can_measure: true, measuring: { since: AT, job: 'job:1' } });
      renderStructuredPoolsTopology(host, {
        is_observer_mode: false,
        pools: [btrfs({ measuring: { since: AT, job: 'job:1' } })],
      });
      await vi.waitFor(async () => {
        await vi.advanceTimersByTimeAsync(5000);
        expect(api.get).toHaveBeenCalledWith('/api/storage/pools/media/compress-savings');
      });
      expect(host.querySelector('.btn-pool-measure-cancel')?.getAttribute('data-pool-name')).toBe('Media');
    } finally {
      vi.useRealTimers();
    }
  });

  it("a click in the pool's details asks first", async () => {
    admin();
    document.body.innerHTML = '<div id="topo"></div>';
    const host = /** @type {HTMLElement} */ (document.getElementById('topo'));
    renderStructuredPoolsTopology(host, { is_observer_mode: false, pools: [btrfs({})] });
    /** @type {HTMLElement} */ (host.querySelector('.btn-pool-measure')).click();
    await vi.waitFor(() => expect(showConfirmToast).toHaveBeenCalled());
    expect(vi.mocked(showConfirmToast).mock.calls[0][0]).toBe('Measure savings on “Media”');
  });
});
