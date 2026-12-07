// A copy that still holds private folders the running system lacks: the list says so and offers to
// bring them back (asked first, as Make permanent is, with the usual go-ahead in the button's own words);
// the answer says what came back and what stayed.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const post = vi.fn();
const showConfirmToast = vi.fn((_title, _body, onConfirm) => onConfirm());
const showToast = vi.fn();
vi.mock('../api.js', () => ({ api: { get: vi.fn(), post, delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showConfirmToast, showToast }));

const dlg = await import('../components/management/boot-envs-dialog.js');

const sam = { path: '/mnt/storage/homes/sam', person: 'sam' };
const env = (holds) => ({
  root_fs: 'btrfs',
  supports_boot_envs: true,
  menu_entries: true,
  snapshots: [{ name: '@kiboto-pre-rollback-1', kind: 'rollback', made_at: 1, holds }],
});

describe('bringing private folders back from a copy', () => {
  beforeEach(() => {
    post.mockReset();
    showToast.mockClear();
    showConfirmToast.mockClear();
  });

  it('the list says what a copy holds and offers to bring it back', () => {
    document.body.innerHTML = String(dlg.renderBootEnvironmentsBox(env([{ ...sam, back: true }])));
    expect(document.querySelector('[data-hbe-holds]')?.textContent).toContain('private folders of sam');
    expect(document.querySelector('[data-hbe-bring]')?.getAttribute('data-hbe-bring')).toBe('@kiboto-pre-rollback-1');
    document.body.innerHTML = String(dlg.renderBootEnvironmentsBox(env([{ ...sam, back: false }])));
    expect(document.querySelector('[data-hbe-holds]')?.textContent).toContain('so they stay in the copy');
    expect(document.querySelector('[data-hbe-bring]')).toBeNull();
    document.body.innerHTML = String(dlg.renderBootEnvironmentsBox(env([])));
    expect(document.querySelector('[data-hbe-holds]')).toBeNull();
  });

  it('asks first, then says what came back and what stayed', async () => {
    const show = vi.fn();
    post.mockResolvedValue({
      root_fs: 'btrfs',
      moved: [sam],
      stay: [{ path: '/srv/x', person: '', why: 'not_empty' }],
    });
    dlg.bringBack('@kiboto-pre-rollback-1', show);
    await vi.waitFor(() => expect(show).toHaveBeenCalled());
    expect(showConfirmToast.mock.calls[0][0]).toBe('Bring these private folders back?');
    // nothing is deleted: the primary go-ahead, never a delete's red
    expect(showConfirmToast.mock.calls[0][4]).toMatchObject({
      destructive: false,
      okText: 'Bring these private folders back',
    });
    expect(post).toHaveBeenCalledWith(
      '/api/system/machine/boot-environments/bring-back',
      { name: '@kiboto-pre-rollback-1' },
      { confirmed: true }
    );
    expect(showToast).toHaveBeenCalledWith('Brought back: sam', 'success');
    expect(showToast).toHaveBeenCalledWith('Still in the copy: /srv/x', 'warning');
  });

  it('a refusal is said', async () => {
    post.mockRejectedValue(Object.assign(new Error('There is no such copy.'), { body: {} }));
    dlg.bringBack('@kiboto-pre-gone-1', vi.fn());
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
    expect(showToast.mock.calls[0][0]).toContain("Couldn't bring the folders back");
    expect(showToast.mock.calls[0][1]).toBe('error');
  });
});
