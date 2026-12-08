// A copy from another machine comes back only from one the root service holds a record of; the first
// time, the page asks for your password (OS10-DOOR-5).
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { openBringBack } from '../components/management/repl-bring-back.js';
import { openCopies } from '../components/vm/backup-plans.js';

vi.mock('../toast.js', async (orig) => ({
  ...(await orig()),
  showToast: vi.fn(),
  showConfirmToast: vi.fn((a, b, c) => (typeof c === 'function' ? c() : undefined)),
  showDangerConfirm: vi.fn((a, b, c) => (typeof c === 'function' ? c() : undefined)),
}));

const flush = async (n = 6) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const needed = () =>
  Object.assign(new Error('Bringing a copy back from nas2 needs an administrator to confirm that machine.'), {
    status: 409,
    error: 'admin_password_needed',
    body: { detail: 'Bringing a copy back from nas2 needs an administrator to confirm that machine.' },
  });
const dialog = () => document.getElementById('elevation-password');
const cancelDialog = () => dialog().closest('.smart-modal-window').querySelector('button').click();

describe('a copy from another machine asks for the password the first time', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.mocked(showToast).mockClear();
    document.body.innerHTML = '';
  });

  it('brings the copy back once the password is given; cancel starts nothing', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ copies: ['kiboto-repl-a-20261201-010000'] });
    const post = vi.spyOn(api, 'post').mockRejectedValueOnce(needed()).mockResolvedValueOnce({ status: 'started' });
    const overlay = await openBringBack('j1', 'Photos');
    const go = /** @type {HTMLButtonElement} */ (overlay.querySelector('#repl-back-go'));
    const pressed = go.onclick();
    await flush();
    expect(dialog().closest('.smart-modal-window').textContent).toContain('nas2');
    /** @type {HTMLInputElement} */ (dialog()).value = 'pw';
    document.getElementById('elevation-allow').click();
    await pressed;
    expect(post.mock.calls[1]).toEqual([
      '/api/storage/replication/jobs/j1/bring-back',
      { snapshot: 'kiboto-repl-a-20261201-010000', current_password: 'pw' },
    ]);
    expect(vi.mocked(showToast).mock.calls.at(-1)[1]).toBe('success');

    vi.mocked(showToast).mockClear();
    post.mockReset().mockRejectedValueOnce(needed());
    const again = await openBringBack('j1', 'Photos');
    const go2 = /** @type {HTMLButtonElement} */ (again.querySelector('#repl-back-go'));
    const pressed2 = go2.onclick();
    await flush();
    cancelDialog();
    await pressed2;
    expect(showToast).not.toHaveBeenCalled();
    expect(go2.disabled).toBe(false); // nothing started: it can be pressed again
    expect(document.getElementById('repl-back-overlay')).not.toBeNull();
  });

  it('a machine restore without the password is not said as restored, nor as failed', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ copies: [{ snapshot: 'kiboto-repl-x-20261203-010000', at: 1 }] });
    vi.spyOn(api, 'post').mockRejectedValueOnce(needed());
    const plan = { id: 'abcdef123456', name: 'Nightly', target: { type: 'remote_ssh', host: 'nas2' } };
    await openCopies(plan, { id: 'v1', name: 'web', state: 'stopped' });
    await flush();
    document.querySelector('#modal-vm-plan-copies [data-copy-act="new"]').click();
    await flush();
    cancelDialog();
    await flush();
    expect(showToast).not.toHaveBeenCalled();
  });
});
