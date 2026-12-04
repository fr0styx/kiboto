// Review of the 4 Dec fixes (R5-SECSTORE-3): a kept copy whose pool is away says so and cannot be
// deleted, and an open Storage page stops asking for the list after a while.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { keptHtml, renderKeptCopies, sizeSaid } from '../components/kept-copies.js';

const ROW = {
  id: 'a1b2c3d4e5f6',
  path: '/mnt/nvme/appdata/kuma.before-restore-20261204-101500',
  origin: 'app_restore',
  label: 'kuma',
  made_at: 1764843300,
  size: null,
  files: null,
  age_days: 1,
};

function mountIt() {
  document.body.innerHTML = '<section id="kept-copies-mount" hidden></section>';
  const mount = /** @type {HTMLElement} */ (document.getElementById('kept-copies-mount'));
  Object.defineProperty(mount, 'offsetParent', { get: () => document.body });
  return mount;
}

describe('kept copies, review fixes (R5-SECSTORE-3)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
    document.body.innerHTML = '';
  });

  it('says a pool is away and offers no delete for its copy', () => {
    const away = { ...ROW, away: true };
    expect(sizeSaid(away)).toBe('Pool not available');
    const out = String(keptHtml({ copies: [away], total: 0 }));
    expect(out).toContain('Pool not available');
    expect(out).toMatch(/data-kept-delete="a1b2c3d4e5f6" disabled/);
  });

  it('does not keep asking while the only unknown size is on a pool that is away', async () => {
    vi.useFakeTimers();
    const mount = mountIt();
    const get = vi.spyOn(api, 'get').mockResolvedValue({ copies: [{ ...ROW, away: true }], total: 0 });
    await renderKeptCopies(mount);
    await vi.advanceTimersByTimeAsync(20000);
    expect(get).toHaveBeenCalledTimes(1);
  });

  it('stops asking after about three minutes even when a size is still being counted', async () => {
    vi.useFakeTimers();
    const mount = mountIt();
    const get = vi.spyOn(api, 'get').mockResolvedValue({ copies: [ROW], total: 0 });
    await renderKeptCopies(mount);
    await vi.advanceTimersByTimeAsync(4000 * 60);
    expect(get).toHaveBeenCalledTimes(46); // the first look and 45 more
    await vi.advanceTimersByTimeAsync(4000 * 10);
    expect(get).toHaveBeenCalledTimes(46);
    await renderKeptCopies(mount); // opening the page again looks again
    expect(get).toHaveBeenCalledTimes(47);
  });
});
