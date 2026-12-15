/** NUX-20: the VM snapshots and backups dialog reads as plain, translatable words (Disc images: vmcv_e_pages). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { openVmSnapshotsModal } from '../components/vm-manager.js';
import { vmState } from '../components/vm/state.js';
import { api } from '../api.js';
import { showConfirmToast } from '../toast.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true), getToken: vi.fn(() => 'x') },
}));

// showDangerConfirm is the same question, marked destructive (SET-00): one mock records both
vi.mock('../toast.js', () => {
  const ask = vi.fn();
  return {
    showToast: vi.fn(),
    showConfirmToast: ask,
    showDangerConfirm: ask,
    showPromptToast: vi.fn(),
    showBottomSheet: vi.fn(),
  };
});

const flush = () => new Promise((r) => setTimeout(r, 0));
const VM = { id: 'vm1', name: 'files', state: 'stopped' }; // snapshot actions are open only while it is off

describe('snapshots and backups (NUX-20)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('lists snapshots by type and asks before going back or deleting', async () => {
    api.get.mockResolvedValue([
      { name: 'before-update', date: '2026-11-01 10:00', size_formatted: '1 GB', is_live: true },
      { name: 'clean', created_at: '2026-10-01', is_live: false },
    ]);
    await openVmSnapshotsModal('vm1', VM);
    await flush();
    const modal = document.getElementById('modal-vm-snapshots');
    const text = modal.textContent;
    for (const w of [
      'Snapshots',
      'Full backups',
      'Snapshots of this VM',
      'New snapshot',
      'Taken',
      'Type',
      'Memory and all disks',
      'All disks',
      'Full VM backups',
    ]) {
      expect(text).toContain(w);
    }
    expect(modal.querySelector('#btn-cancel-take-snapshot').textContent).toBe('Cancel');
    expect(modal.querySelector('#btn-submit-take-snapshot').textContent).toBe('Save the snapshot');

    modal.querySelector('.btn-snap-revert').click();
    const ask = document.getElementById('modal-vm-revert');
    expect(ask.textContent).toContain(
      'Go back to the snapshot “before-update” of files? Changes made since then are lost.'
    );
    expect(ask.querySelector('#vmx-pre-snap').checked).toBe(true); // a snapshot of now first, unless unticked
    expect(ask.querySelector('[data-x="go"]').className).toContain('is-danger');
    ask.remove();
    modal.querySelector('.btn-snap-del').click();
    expect(showConfirmToast.mock.calls.at(-1)[0]).toBe('Delete the snapshot “before-update”? This can’t be undone.');
  });

  it('says when the snapshots could not be loaded', async () => {
    api.get.mockRejectedValueOnce(new Error('disk busy'));
    await openVmSnapshotsModal('vm1', VM);
    await flush();
    expect(document.getElementById('vm-snapshots-container').textContent).toBe(
      'Could not load the snapshots: disk busy'
    );
    api.get.mockRejectedValueOnce({ detail: 'no qemu-img' });
    await openVmSnapshotsModal('vm1', VM);
    await flush();
    expect(document.getElementById('vm-snapshots-container').textContent).toBe(
      'Could not load the snapshots: no qemu-img'
    );
  });

  it('lists backups, says when there are none, and asks before restoring or deleting', async () => {
    api.get.mockResolvedValue([]);
    await openVmSnapshotsModal('vm1', VM);
    await flush();
    const modal = document.getElementById('modal-vm-snapshots');

    api.get.mockResolvedValueOnce({ backups: [] });
    modal.querySelector('#tab-btn-backups').click();
    await flush();
    expect(modal.querySelector('#vm-backups-container').textContent.trim()).toContain(
      'No backups of this VM yet. “Back up now” saves'
    );

    api.get.mockResolvedValueOnce({
      backups: [{ id: 'bk-1', filename: 'files.tar.gz', created_at_iso: '2026-11-02', size_formatted: '3 GB' }],
    });
    modal.querySelector('#tab-btn-backups').click();
    await flush();
    const box = modal.querySelector('#vm-backups-container');
    expect(box.textContent).toContain('2026-11-02');
    expect(box.querySelector('[data-bk-act="replace"]').textContent.trim()).toBe('Restore');
    expect(box.querySelector('[data-bk-act="new"]').textContent.trim()).toBe('Restore as a new machine');
    expect(box.querySelector('[data-bk-act="delete"]').textContent.trim()).toBe('Delete');
    box.querySelector('[data-bk-act="replace"]').click();
    expect(showConfirmToast.mock.calls.at(-1)[0]).toBe(
      'Restore files from the backup “bk-1”? Its disks and settings are replaced by the backup’s.'
    );
    box.querySelector('[data-bk-act="delete"]').click();
    expect(showConfirmToast.mock.calls.at(-1)[0]).toBe('Delete the backup “bk-1”? This can’t be undone.');

    api.get.mockRejectedValueOnce(new Error('offline'));
    modal.querySelector('#tab-btn-backups').click();
    await flush();
    expect(modal.querySelector('#vm-backups-container .vmx-bk-body').textContent).toBe(
      'Could not load the backups: offline'
    );
    api.get.mockRejectedValueOnce({ detail: 'gone' });
    modal.querySelector('#tab-btn-backups').click();
    await flush();
    expect(modal.querySelector('#vm-backups-container .vmx-bk-body').textContent).toBe(
      'Could not load the backups: gone'
    );
  });
});
