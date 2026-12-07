import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));

import { api } from '../api.js';
import { runSnapshotNow } from '../components/snapshot-browser.js';

describe('"Snapshot now" when the snapshot is not taken', () => {
  beforeEach(() => vi.clearAllMocks());

  it('passes on what a taken snapshot answers', async () => {
    api.post.mockResolvedValue({ ok: true, name: 'photos@auto-1', detail: '' });
    expect(await runSnapshotNow('photos')).toEqual({ ok: true, name: 'photos@auto-1', detail: '' });
    expect(api.post).toHaveBeenCalledWith('/api/snapshots/schedules/photos/run', {});
  });

  it("reads the reason from the error answer's detail", async () => {
    const err = Object.assign(new Error('explained'), {
      status: 409,
      body: { detail: 'sam: homes.sam is a folder, not a ZFS dataset of its own' },
    });
    api.post.mockRejectedValue(err);
    expect(await runSnapshotNow('homes')).toEqual({
      ok: false,
      name: '',
      detail: 'sam: homes.sam is a folder, not a ZFS dataset of its own',
    });
  });

  it('falls back to the error message when the answer had no body', async () => {
    api.post.mockRejectedValue(new Error('Request failed (HTTP 502)'));
    expect((await runSnapshotNow('a b')).detail).toBe('Request failed (HTTP 502)');
    expect(api.post).toHaveBeenCalledWith('/api/snapshots/schedules/a%20b/run', {});
  });
});
