import { describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn() }, auth: {} }));
const { api } = await import('../api.js');
const { restorePair, planHtml } = await import('../components/restore-box.js');
const { restoreFiles, startApps, loadApps } = await import('../components/restore-box-apps.js');

const first = { full_id: 'a'.repeat(64), paths: ['/first'] };
const second = { full_id: 'b'.repeat(64), paths: ['/second'] };
const earlier = { full_id: 'c'.repeat(64), files_id: first.full_id };
const state = { repo: { id: 'usb' }, versions: [second, first], settings: [earlier] };

describe('recovery kit versions', () => {
  it('shows the matched pair when the newest files lack a settings copy', () => {
    expect(restorePair(state)).toMatchObject({ newest: first, copy: earlier, matched: true });
    const html = planHtml(state);
    expect(html).toContain('/first');
    expect(html).not.toContain('/second');
    expect(html).toContain('Newer files can be restored separately');
    expect(planHtml({ ...state, settings: [{ id: 'legacy' }] })).toContain('Check the dates');
  });

  it('keeps the restored settings pinned through a new backup and pruning', () => {
    const newer = { full_id: 'd'.repeat(64), files_id: second.full_id };
    const pending = {
      ...state,
      settings: [newer, earlier],
      flow: { state: 'files_pending', repo: 'usb', files_id: first.full_id },
    };
    expect(restorePair(pending)).toMatchObject({ newest: first, copy: earlier });
    expect(restorePair({ ...pending, flow: { ...pending.flow, state: 'done' } }).newest).toBe(first);
    expect(restorePair({ ...pending, flow: { state: 'none' } }).newest).toBe(second);
    expect(restorePair({ ...state, settings: [earlier, earlier] }).matched).toBe(false);
    expect(restorePair({ ...pending, versions: [second] }).newest).toBeUndefined();
    expect(restorePair({ ...pending, repo: { id: 'other' } }).newest).toBeUndefined();
  });

  it('never offers a stale retry for a different repository, forgotten pair, or older unpinned result', () => {
    const flow = {
      state: 'done',
      repo: 'usb',
      files_id: first.full_id,
      results: { wiki: { status: 'needs_tag_ok', image: 'wiki:1' } },
    };
    for (const invalid of [
      { repo: { id: 'elsewhere' } },
      { versions: [second] },
      { settings: [] },
      { flow: { ...flow, files_id: '' } },
    ]) {
      const page = planHtml({ ...state, flow, ...invalid });
      expect(page).not.toContain('data-rb="tag"');
      expect(page).not.toContain('data-rb="apps"');
      expect(page).toContain('data-rb="close"');
    }
  });

  it('uses the displayed file ID for every request including the overwrite retry', async () => {
    api.get.mockResolvedValue({});
    api.post
      .mockRejectedValueOnce(Object.assign(new Error(), { status: 409, body: { ask: 'apps_overwrite' } }))
      .mockResolvedValue({});
    await loadApps('usb', first.full_id);
    expect(api.get).toHaveBeenCalledWith(`/api/offsite/repos/usb/snapshots/${first.full_id}/apps`);
    await restoreFiles('usb', async () => true, first.full_id);
    await startApps('usb', ['wiki'], [], first.full_id);
    expect(api.post.mock.calls.map(([, request]) => request.snapshot)).toEqual(Array(3).fill(first.full_id));
  });
});
