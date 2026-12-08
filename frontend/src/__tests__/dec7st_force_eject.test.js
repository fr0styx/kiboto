/** FORCE-EJECT: a busy eject names each program (name and number) before anything is stopped; on
 * the yes only those are stopped, and the system, a kernel task or Kiboto itself is never offered. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
}));
import { showToast, showDangerConfirm } from '../toast.js';
import { api, ApiError } from '../api.js';
import { askToForceEject, holderWords } from '../components/chassis-visualizer.js';

const holders = [
  { pid: 1234, name: 'tail', kind: 'other' },
  { pid: 2222, name: 'rclone', kind: 'service' },
];

describe('force eject (FORCE-EJECT)', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('names each program and why some are never stopped', () => {
    expect(holderWords(holders[0])).toBe('tail (1234)');
    expect(holderWords(holders[1])).toBe('rclone (2222): a Kiboto service, stopped cleanly');
    expect(holderWords({ pid: 1, name: 'systemd', kind: 'protected', why: 'system' })).toBe(
      'systemd (1): the system itself'
    );
    expect(holderWords({ pid: 9, name: 'kworker', kind: 'protected', why: 'kernel' })).toBe(
      'kworker (9): a kernel task'
    );
    expect(holderWords({ pid: 77, name: 'python3', kind: 'protected', why: 'kiboto' })).toBe(
      'python3 (77): Kiboto itself'
    );
  });

  it('asks first with the list, then stops exactly those and ejects', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'exported' });
    let yes;
    showDangerConfirm.mockImplementation((title, msg, ok) => {
      expect(msg).toContain('These programs have files open on usb:\ntail (1234)\nrclone (2222)');
      expect(msg).toContain('ended after 10 seconds');
      yes = ok;
    });
    const done = vi.fn();
    askToForceEject('usb', holders, done);
    expect(post).not.toHaveBeenCalled();
    await yes();
    expect(post).toHaveBeenCalledWith('/api/storage/pools/usb/export', { force: true, pids: [1234, 2222] });
    expect(done).toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith('Pool "usb" was ejected.', 'success');
  });

  it('offers no force when the system, a kernel task or Kiboto holds it', () => {
    askToForceEject('usb', [...holders, { pid: 77, name: 'python3', kind: 'protected', why: 'kiboto' }]);
    expect(showDangerConfirm).not.toHaveBeenCalled();
    expect(showToast.mock.calls.at(-1)[0]).toBe(
      "Kiboto can't stop what holds usb, so it stays: tail (1234), rclone (2222): a Kiboto service, stopped cleanly, python3 (77): Kiboto itself. Try again in a moment."
    );
  });

  it('says what still holds it when the eject could not go through', async () => {
    const still = new ApiError('in use', {
      status: 409,
      error: 'pool_in_use',
      body: { holders: [{ pid: 1234, name: 'tail', kind: 'other' }] },
    });
    vi.spyOn(api, 'post').mockRejectedValueOnce(still).mockRejectedValueOnce(new Error('zpool said no'));
    showDangerConfirm.mockImplementation((title, msg, ok) => ok());
    askToForceEject('usb', holders);
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith('Still in use, so nothing was ejected: tail (1234).', 'error')
    );
    askToForceEject('usb', holders);
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('zpool said no', 'error'));
  });
});
