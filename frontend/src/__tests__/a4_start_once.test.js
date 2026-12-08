// "Start from this copy once" (A4) in the dialog of copies kept before updates.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { showConfirmToast, showToast } from '../toast.js';
import { renderBootEnvironmentsBox, openBootEnvironmentsDialog } from '../components/management/boot-envs-dialog.js';

vi.mock('../toast.js', async (orig) => ({ ...(await orig()), showToast: vi.fn(), showConfirmToast: vi.fn() }));

const COPY = { name: '@kiboto-pre-2.1.1-1', kind: 'kiboto', before: '2.1.1', made_at: 1796040000, created: 'x' };
const ENV = { root_fs: 'btrfs', supports_boot_envs: true, menu_entries: true, snapshots: [COPY], start_once: '' };
const flush = () => new Promise((r) => setTimeout(r, 0));

describe('start from a copy once', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.mocked(showToast).mockClear();
    vi.mocked(showConfirmToast).mockClear();
    document.body.innerHTML = '';
  });

  it('offers it on each copy where the boot menu lists them', () => {
    const host = document.createElement('div');
    host.innerHTML = renderBootEnvironmentsBox(ENV);
    expect(host.querySelector('[data-hbe-once]').getAttribute('data-hbe-once')).toBe(COPY.name);
    host.innerHTML = renderBootEnvironmentsBox({ ...ENV, menu_entries: false });
    expect(host.querySelector('[data-hbe-once]')).toBeNull();
    host.innerHTML = renderBootEnvironmentsBox({ ...ENV, started_from: { name: COPY.name, made_at: 1 } });
    expect(host.querySelector('[data-hbe-once]')).toBeNull(); // not while running from a copy
    host.innerHTML = renderBootEnvironmentsBox({ ...ENV, root_fs: 'zfs' });
    expect(host.querySelector('[data-hbe-once]')).toBeNull();
  });

  it('says which copy the next start runs, and that Kiboto does not restart', () => {
    const host = document.createElement('div');
    host.innerHTML = renderBootEnvironmentsBox({ ...ENV, start_once: COPY.name });
    expect(host.querySelector('#hbe-once-note').textContent).toContain('Kiboto does not restart the machine');
    expect(host.querySelector('[data-hbe-cancel-once]')).not.toBeNull();
    expect(host.querySelector('[data-hbe-once]')).toBeNull();
    expect(host.textContent).toContain('Chosen for the next start');
  });

  it('asks first, then chooses; cancel takes it back', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(ENV);
    const post = vi.spyOn(api, 'post').mockResolvedValue({ ...ENV, start_once: COPY.name });
    const del = vi.spyOn(api, 'delete').mockResolvedValue(ENV);
    const dlg = await openBootEnvironmentsDialog();
    dlg.querySelector('[data-hbe-once]').click();
    expect(showConfirmToast).toHaveBeenCalledTimes(1);
    // nothing is lost: the usual go-ahead, labelled as the button is, not the red of a delete
    expect(vi.mocked(showConfirmToast).mock.calls[0][4]).toMatchObject({
      destructive: false,
      okText: 'Start from this copy once',
    });
    expect(post).not.toHaveBeenCalled(); // nothing before the answer
    await vi.mocked(showConfirmToast).mock.calls[0][2]();
    expect(post).toHaveBeenCalledWith('/api/system/machine/boot-environments/start-once', { name: COPY.name }, {});
    expect(dlg.querySelector('#hbe-once-note')).not.toBeNull();
    dlg.querySelector('[data-hbe-cancel-once]').click();
    await flush();
    expect(del).toHaveBeenCalledWith('/api/system/machine/boot-environments/start-once');
    expect(dlg.querySelector('#hbe-once-note')).toBeNull();
  });

  it('a refusal is said', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(ENV);
    vi.spyOn(api, 'post').mockRejectedValue(new Error('There is no such copy.'));
    const dlg = await openBootEnvironmentsDialog();
    dlg.querySelector('[data-hbe-once]').click();
    await vi.mocked(showConfirmToast).mock.calls[0][2]();
    expect(vi.mocked(showToast).mock.calls.at(-1)[1]).toBe('error');
  });
});
