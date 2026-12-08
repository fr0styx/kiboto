// An older Kiboto (an update, a copy of the system) asks for your password first (OS10-DOOR-7).
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { showConfirmToast, showToast } from '../toast.js';
import { postWithOwnPassword } from '../components/admin-password.js';
import { openBootEnvironmentsDialog } from '../components/management/boot-envs-dialog.js';
import { postUpdate } from '../components/management/system.js';

vi.mock('../toast.js', async (orig) => ({ ...(await orig()), showToast: vi.fn(), showConfirmToast: vi.fn() }));

const COPY = { name: '@kiboto-pre-2.1.1-1', kind: 'kiboto', before: '2.1.1', made_at: 1796040000, created: 'x' };
const ENV = { root_fs: 'btrfs', supports_boot_envs: true, menu_entries: true, snapshots: [COPY], start_once: '' };
const flush = () => new Promise((r) => setTimeout(r, 0));
const needed = () =>
  Object.assign(new Error('Confirm with your password.'), {
    status: 409,
    error: 'admin_password_needed',
    body: { detail: 'Confirm with your password.' },
  });

/** Types a password in the dialog and allows. */
async function typePassword(pw) {
  await flush();
  const box = /** @type {HTMLInputElement} */ (document.getElementById('elevation-password'));
  box.value = pw;
  document.getElementById('elevation-allow').click();
  await flush();
}

describe('an older Kiboto asks for the password', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.mocked(showToast).mockClear();
    vi.mocked(showConfirmToast).mockClear();
    document.body.innerHTML = '';
  });

  it('sends the same options with the password as without it', async () => {
    const post = vi.spyOn(api, 'post').mockRejectedValueOnce(needed()).mockResolvedValueOnce({ ok: true });
    const got = postWithOwnPassword('/api/x', { name: 'a' }, { confirmed: true });
    await typePassword('pw1');
    expect(await got).toEqual({ ok: true });
    expect(post.mock.calls[0]).toEqual(['/api/x', { name: 'a' }, { confirmed: true }]);
    expect(post.mock.calls[1]).toEqual(['/api/x', { name: 'a', current_password: 'pw1' }, { confirmed: true }]);
  });

  it('making an older copy permanent sends the password; cancel chooses nothing', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(ENV);
    const post = vi
      .spyOn(api, 'post')
      .mockRejectedValueOnce(needed())
      .mockResolvedValueOnce({ ...ENV, promote: COPY.name });
    const dlg = await openBootEnvironmentsDialog();
    dlg.querySelector('[data-hbe-promote]').click();
    await flush(); // the confirm first reads what the copy's accounts would change
    const promoted = vi.mocked(showConfirmToast).mock.calls.at(-1)[2]();
    await typePassword('pw2');
    await promoted;
    expect(post.mock.calls.at(-1)).toEqual([
      '/api/system/machine/boot-environments/promote',
      { name: COPY.name, current_password: 'pw2' },
      { confirmed: true },
    ]);
    expect(vi.mocked(showToast).mock.calls.at(-1)[1]).toBe('success');

    vi.mocked(showToast).mockClear();
    post.mockReset().mockRejectedValueOnce(needed());
    dlg.querySelector('[data-hbe-once]').click();
    const once = vi.mocked(showConfirmToast).mock.calls.at(-1)[2]();
    await flush();
    document.querySelector('#elevation-password').closest('.smart-modal-window').querySelector('button').click();
    await once;
    expect(post).toHaveBeenCalledTimes(1);
    expect(showToast).not.toHaveBeenCalled(); // nothing chosen, nothing said as done
  });

  it('an update to an older version without the password starts nothing', async () => {
    vi.spyOn(api, 'post').mockRejectedValueOnce(needed());
    const got = postUpdate('stable');
    await flush();
    document.querySelector('#elevation-password').closest('.smart-modal-window').querySelector('button').click();
    expect(await got).toBeNull();
  });
});
