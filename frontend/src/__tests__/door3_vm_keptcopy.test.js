/** feat-vm-keptcopy (door3-1): "Go back to the kept copy" in the kept copy's dialog, for an
 *  administrator only, only while the machine is off, after a danger confirm that says the smaller
 *  disk and what was written to it since are deleted. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showDangerConfirm, showToast } from '../toast.js';
import { openKeptCopyDialog } from '../components/vm/free-space.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true) },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const GB = 1024 ** 3;
const VM = { id: 'vm-den', name: 'Den', state: 'stopped', compact_kept: { bytes: 41 * GB, started: false } };
const back = (modal) => /** @type {HTMLButtonElement | null} */ (modal.querySelector('[data-x="back"]'));

beforeEach(() => {
  document.body.innerHTML = '';
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['system:config'] };
});
afterEach(() => {
  vi.clearAllMocks();
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

describe('going back to the kept copy', () => {
  it('is offered to an administrator before and after a start', async () => {
    const modal = openKeptCopyDialog(VM);
    const btn = back(modal);
    expect(btn?.textContent).toBe('Go back to the kept copy');
    expect(btn?.disabled).toBe(false);
    expect(modal.querySelector('[data-x="remove"]')).toBeNull();
    btn?.click();
    expect(document.querySelector('#modal-vm-kept')).toBeNull();
    const [title, question, yes] = vi.mocked(showDangerConfirm).mock.calls[0];
    expect(title).toBe('Go back to the kept copy');
    expect(question).toContain('Put Den back on its disk as it was');
    expect(question).toContain('everything Den wrote to it since, is deleted');
    vi.mocked(api.post).mockResolvedValue({ bytes: 41 * GB });
    await yes();
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-den/free-space/kept/go-back', {});
    expect(showToast).toHaveBeenCalledWith('Den is back on its disk as it was.', 'success');
    vi.mocked(api.post).mockRejectedValue(new Error('Shut it down first'));
    await yes();
    expect(showToast).toHaveBeenLastCalledWith('Not changed: Shut it down first', 'error');
    const after = openKeptCopyDialog({ ...VM, compact_kept: { bytes: GB, started: true } });
    expect(back(after)).not.toBeNull();
    expect(after.querySelector('[data-x="remove"]')).not.toBeNull();
  });

  it('waits for the machine to be shut down', () => {
    const modal = openKeptCopyDialog({ ...VM, state: 'running' });
    expect(back(modal)?.disabled).toBe(true);
    expect(modal.textContent).toContain('Shut Den down first to go back to the kept copy.');
  });

  it('is not offered to someone who only manages machines', () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:manage'] };
    const modal = openKeptCopyDialog({ ...VM, state: 'running' });
    expect(back(modal)).toBeNull();
    expect(modal.textContent).not.toContain('Shut Den down first');
  });
});
