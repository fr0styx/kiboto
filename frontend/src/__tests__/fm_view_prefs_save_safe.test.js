/** The account save Files makes a moment after a view change never throws out of its timer: before
 *  13 Dec a test with no "put" in its API stand-in made that timer throw after the test, and the whole
 *  frontend suite failed on an "unhandled error" now and then. */
import { afterEach, describe, expect, it, vi } from 'vitest';

const put = vi.fn();
vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: (...a) => put(...a) } }));

const { saveFilesView } = await import('../components/fm-view-prefs.js');

afterEach(() => {
  vi.useRealTimers();
  put.mockReset();
  delete globalThis.kibotoUser;
});

describe('the delayed save of a Files view change', () => {
  it('saves the choice to the account after the wait', async () => {
    vi.useFakeTimers();
    globalThis.kibotoUser = { username: 'sam', preferences: {} };
    put.mockResolvedValue({});
    saveFilesView({ view: 'grid', sort: 'name', sort_dir: 'asc', hidden: false }, 600);
    expect(put).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(600);
    expect(put).toHaveBeenCalledWith(
      '/api/auth/me/preferences',
      expect.objectContaining({ files: expect.objectContaining({ view: 'grid' }) })
    );
  });

  it('a save that throws at once stays inside the timer', async () => {
    vi.useFakeTimers();
    globalThis.kibotoUser = { username: 'sam', preferences: {} };
    put.mockImplementation(() => {
      throw new TypeError('api.put is not a function');
    });
    const seen = [];
    const onError = (e) => seen.push(e);
    process.on('uncaughtException', onError);
    process.on('unhandledRejection', onError);
    try {
      saveFilesView({ view: 'list', sort: 'name', sort_dir: 'asc', hidden: false }, 600);
      await vi.advanceTimersByTimeAsync(600);
      await Promise.resolve();
    } finally {
      process.off('uncaughtException', onError);
      process.off('unhandledRejection', onError);
    }
    expect(put).toHaveBeenCalledTimes(1);
    expect(seen).toEqual([]);
  });

  it('a save the server refuses stays inside the timer', async () => {
    vi.useFakeTimers();
    globalThis.kibotoUser = { username: 'sam', preferences: {} };
    put.mockRejectedValue(new Error('offline'));
    const seen = [];
    const onError = (e) => seen.push(e);
    process.on('unhandledRejection', onError);
    try {
      saveFilesView({ view: 'list', sort: 'name', sort_dir: 'asc', hidden: false }, 600);
      await vi.advanceTimersByTimeAsync(600);
      await Promise.resolve();
    } finally {
      process.off('unhandledRejection', onError);
    }
    expect(seen).toEqual([]);
  });
});
