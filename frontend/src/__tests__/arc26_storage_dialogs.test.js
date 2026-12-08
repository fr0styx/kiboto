/** ARC-26 / NUX-20: destroying and ejecting pools, removing shares: asked and reported in the reader's language. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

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
const { api, ApiError } = await import('../api.js');
const { showToast, showConfirmToast } = await import('../toast.js');
const { setLanguage } = await import('../i18n.js');
const { renderStructuredPoolsTopology } = await import('../components/chassis-visualizer.js');

const lastToast = () => showToast.mock.calls.at(-1);
const lastConfirm = () => showConfirmToast.mock.calls.at(-1);
const POOLS = {
  is_observer_mode: false,
  platform: 'generic_linux',
  pools: [{ id: 'tank', name: 'tank', fs_type: 'btrfs', disks: [], status: 'ONLINE' }],
};

describe('storage pool dialogs', () => {
  let box;
  beforeEach(async () => {
    vi.restoreAllMocks();
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="topo"></div>';
    box = document.getElementById('topo');
    vi.spyOn(api, 'get').mockResolvedValue(POOLS);
    renderStructuredPoolsTopology(box, POOLS);
    await setLanguage('en');
  });

  it('has no Destroy button: it only disconnected, and Safely eject does that', () => {
    expect(box.querySelector('.btn-pool-destroy')).toBeNull();
    expect(box.querySelector('.btn-pool-export')).not.toBeNull();
  });

  it('ejects a pool, and offers to force it when the pool is busy', async () => {
    box.querySelector('.btn-pool-export').click();
    const [title, msg, onOk, , opts] = lastConfirm();
    expect(title).toBe('Safely eject pool');
    expect(msg).toContain('detach pool "tank"');
    expect(opts.okText).toBe('Safely eject');
    const post = vi.spyOn(api, 'post').mockResolvedValueOnce({});
    await onOk();
    expect(lastToast()).toEqual(['Pool "tank" was ejected. You can unplug it now.', 'success']);

    const held = [{ pid: 1234, name: 'tail', kind: 'other' }];
    post.mockRejectedValueOnce(new ApiError('in use', { status: 409, error: 'pool_in_use', body: { holders: held } }));
    await onOk();
    const [ftitle, fmsg, forceOk, , fopts] = lastConfirm();
    expect(ftitle).toBe('Force eject pool');
    expect(fmsg).toContain('These programs have files open on tank:\ntail (1234)');
    expect(fopts.okText).toBe('Force eject');
    post.mockResolvedValueOnce({});
    await forceOk();
    expect(post).toHaveBeenLastCalledWith('/api/storage/pools/tank/export', { force: true, pids: [1234] });
    expect(lastToast()).toEqual(['Pool "tank" was ejected.', 'success']);
    post.mockRejectedValueOnce(new Error(''));
    await forceOk();
    expect(lastToast()).toEqual(['Could not force-eject the pool', 'error']);

    post.mockRejectedValueOnce(new Error(''));
    await onOk();
    expect(lastToast()).toEqual(['Could not eject the pool', 'error']);
  });

  it('asks in German', async () => {
    await setLanguage('de');
    box.querySelector('.btn-pool-export').click();
    expect(lastConfirm()[0]).toBe('Pool sicher auswerfen');
  });
});
