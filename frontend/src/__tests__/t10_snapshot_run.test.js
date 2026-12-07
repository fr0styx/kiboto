import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));

import { api } from '../api.js';
import { runSnapshotNow, takenText } from '../components/snapshot-browser.js';

describe('"Snapshot now" when the snapshot is not taken', () => {
  beforeEach(() => vi.clearAllMocks());

  it('passes on what a taken snapshot answers', async () => {
    api.post.mockResolvedValue({ ok: true, name: 'photos@auto-1', detail: '' });
    expect(await runSnapshotNow('photos')).toEqual({ ok: true, name: 'photos@auto-1', detail: '' });
    expect(api.post).toHaveBeenCalledWith('/api/snapshots/schedules/photos/run', {});
  });

  it("says the reason as the error explains it, in the reader's language (OS10-UI-17c)", async () => {
    const err = Object.assign(new Error('explained'), {
      status: 409,
      body: { detail: 'sam: homes.sam is a folder, not a ZFS dataset of its own' },
    });
    api.post.mockRejectedValue(err);
    expect(await runSnapshotNow('homes')).toEqual({ ok: false, name: '', detail: 'explained' });
    api.post.mockRejectedValue({ body: { detail: 'only a body' } }); // no message at all: the body's words
    expect((await runSnapshotNow('homes')).detail).toBe('only a body');
  });

  it('falls back to the error message when the answer had no body', async () => {
    api.post.mockRejectedValue(new Error('Request failed (HTTP 502)'));
    expect((await runSnapshotNow('a b')).detail).toBe('Request failed (HTTP 502)');
    expect(api.post).toHaveBeenCalledWith('/api/snapshots/schedules/a%20b/run', {});
  });
});

describe('"Snapshot now" toast', () => {
  it('names the snapshot of a shared folder', () => {
    expect(takenText({ ok: true, name: 'photos@auto-1' })).toBe('Snapshot photos@auto-1 taken.');
  });

  it('counts the private folders, which take one snapshot each and name none', () => {
    const said = takenText({ ok: true, name: '', taken: ['sam', 'den'] });
    expect(said).toBe('Snapshots taken: 2');
    expect(said).not.toMatch(/ {2}/);
  });
});
