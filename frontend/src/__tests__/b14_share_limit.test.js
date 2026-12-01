import { describe, it, expect, vi, beforeEach } from 'vitest';

const get = vi.fn();
const put = vi.fn();
vi.mock('../api.js', () => ({ api: { get, put } }));
const showToast = vi.fn();
const showPromptToast = vi.fn();
vi.mock('../toast.js', () => ({ showToast, showPromptToast }));

const { limitSavedText, typedGb, askShareLimit } = await import('../components/share-limit.js');

describe("a share's size limit (B14)", () => {
  beforeEach(() => vi.clearAllMocks());

  it('reads a typed number of GB', () => {
    expect(typedGb(' 200 ')).toBe(200);
    expect(typedGb('0')).toBe(0);
    expect(typedGb('2.5')).toBeNull();
    expect(typedGb('-1')).toBeNull();
    expect(typedGb('')).toBeNull();
  });

  it('says whether the filesystem holds the limit', () => {
    expect(limitSavedText('photos', { limit_gb: 0 })).toBe('photos has no size limit now.');
    expect(limitSavedText('photos', { limit_gb: 200, enforced: true })).toBe('photos is limited to 200 GB.');
    expect(limitSavedText('photos', { limit_gb: 200, enforced: false, reason: 'ext4 here cannot.' })).toContain(
      "kept for Kiboto's own uploads only. ext4 here cannot."
    );
  });

  it('asks with the limit it has, saves what was typed, refuses what is not a number', async () => {
    get.mockResolvedValueOnce({ limit_gb: 50 });
    put.mockResolvedValueOnce({ limit_gb: 80, enforced: true });
    await askShareLimit('photos');
    const [title, , start, onConfirm] = showPromptToast.mock.calls[0];
    expect(title).toBe('Size limit: photos') && expect(start).toBe('50');
    await onConfirm('80');
    expect(put).toHaveBeenCalledWith('/api/storage/shares/photos/limit', { limit_gb: 80 });
    expect(showToast).toHaveBeenLastCalledWith('photos is limited to 80 GB.', 'success');
    await onConfirm('lots');
    expect(showToast).toHaveBeenLastCalledWith('Type a whole number of GB, or 0 for no limit.', 'error');
    put.mockRejectedValueOnce(new Error('refused'));
    await onConfirm('10');
    expect(showToast).toHaveBeenLastCalledWith('refused', 'error');
    get.mockRejectedValueOnce(new Error('no such share'));
    await askShareLimit('gone');
    expect(showToast).toHaveBeenLastCalledWith('no such share', 'error');
  });
});
