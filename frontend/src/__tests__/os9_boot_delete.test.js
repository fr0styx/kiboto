import { describe, it, expect, vi, beforeEach } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const showToast = vi.fn();

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: apiPost, delete: vi.fn() },
}));
vi.mock('../toast.js', () => ({
  showDangerConfirm: vi.fn(),
  showToast,
}));

const SNAPS = [
  { name: '@kiboto-pre-2.1.3-20261204-1200', kind: 'kiboto', before: '2.1.3', made_at: 1700000000 },
  { name: '@kiboto-pre-packages-20261205-0100', kind: 'apt', made_at: 1700001000 },
];
const ENV = { root_fs: 'btrfs', supports_boot_envs: true, menu_entries: true, snapshots: SNAPS };

describe('boot-envs-dialog: deleting a copy of the system (OS9-OSIMAGE-4)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
    apiPost.mockReset();
    showToast.mockClear();
  });

  it('offers Delete on each copy, but not on the one chosen, while one is to become the main system, or from a copy', async () => {
    const { renderBootEnvironmentsBox } = await import('../components/management/boot-envs-dialog.js');
    const box = document.createElement('div');
    box.innerHTML = renderBootEnvironmentsBox(ENV);
    expect(box.querySelectorAll('[data-hbe-delete]').length).toBe(2);
    box.innerHTML = renderBootEnvironmentsBox({ ...ENV, start_once: SNAPS[0].name });
    expect([...box.querySelectorAll('[data-hbe-delete]')].map((b) => b.getAttribute('data-hbe-delete'))).toEqual([
      SNAPS[1].name,
    ]);
    box.innerHTML = renderBootEnvironmentsBox({ ...ENV, promote_pending: SNAPS[0].name });
    expect(box.querySelector('[data-hbe-delete]')).toBeNull();
    box.innerHTML = renderBootEnvironmentsBox({ ...ENV, started_from: { name: SNAPS[0].name, made_at: 1 } });
    expect(box.querySelector('[data-hbe-delete]')).toBeNull();
  });

  it('deletes through the route (the server asks for the confirmation) and shows the new list', async () => {
    apiGet.mockResolvedValueOnce(ENV);
    apiPost.mockResolvedValueOnce({ ...ENV, snapshots: [SNAPS[1]] });
    const { openBootEnvironmentsDialog } = await import('../components/management/boot-envs-dialog.js');
    const dlg = await openBootEnvironmentsDialog();
    dlg.querySelector(`[data-hbe-delete="${SNAPS[0].name}"]`).click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('The copy was deleted.', 'success'));
    expect(apiPost).toHaveBeenCalledWith('/api/system/machine/boot-environments/delete', { name: SNAPS[0].name });
    expect(dlg.querySelectorAll('[data-hbe-delete]').length).toBe(1);
  });

  it('says nothing when the person cancels, and says why when it fails', async () => {
    apiGet.mockResolvedValue(ENV);
    const { openBootEnvironmentsDialog } = await import('../components/management/boot-envs-dialog.js');
    const dlg = await openBootEnvironmentsDialog();
    apiPost.mockRejectedValueOnce(Object.assign(new Error('Cancelled'), { error: 'cancelled' }));
    dlg.querySelector(`[data-hbe-delete="${SNAPS[0].name}"]`).click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledTimes(1));
    await Promise.resolve();
    expect(showToast).not.toHaveBeenCalled();
    apiPost.mockRejectedValueOnce(Object.assign(new Error('There is no such copy.'), { error: 'boot_delete' }));
    dlg.querySelector(`[data-hbe-delete="${SNAPS[0].name}"]`).click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledTimes(1));
    expect(showToast.mock.calls[0][0]).toContain("Couldn't delete the copy");
    expect(showToast.mock.calls[0][1]).toBe('error');
  });
});
