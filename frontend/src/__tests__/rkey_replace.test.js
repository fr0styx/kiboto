import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
const { api } = await import('../api.js');
const { renderRecoveryKeyCard, replacingNote } = await import('../components/recovery-key-card.js');

const ST = {
  managed: true,
  on: true,
  locked: false,
  to_write_down: false,
  written_down_at: 1764550800,
  sealed_to: 'chip',
};

describe('replacing the data key everywhere (E1)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="recovery-key-card"></div>';
  });

  it('offers it beside a new recovery key, and says when Kiboto starts again', async () => {
    api.get.mockResolvedValue(ST);
    api.post.mockResolvedValue({ ...ST, replacing: true, restarting: true });
    await renderRecoveryKeyCard();
    const btn = /** @type {HTMLButtonElement} */ (document.getElementById('rkey-replace'));
    expect(btn).not.toBeNull();
    btn.click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.post).toHaveBeenCalledWith('/api/system/machine/key/replace', {});
    expect(document.getElementById('rkey-status').textContent).toContain('starting again');
    expect(btn.hidden).toBe(true);
  });

  it('a replacement that waits is said', async () => {
    expect(replacingNote({ replacing: false })).toBe('');
    expect(replacingNote({ replacing: true })).toContain('recovery key of before');
    api.get.mockResolvedValue({ ...ST, replacing: true, to_write_down: true });
    await renderRecoveryKeyCard();
    expect(document.getElementById('rkey-replacing')).not.toBeNull();
  });

  it('a cancelled confirmation changes nothing', async () => {
    api.get.mockResolvedValue(ST);
    api.post.mockRejectedValue({ error: 'cancelled' });
    await renderRecoveryKeyCard();
    document.getElementById('rkey-replace').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(document.getElementById('rkey-replace').hidden).toBe(false);
    expect(document.getElementById('rkey-error').hidden).toBe(true);
  });
});
