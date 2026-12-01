import { describe, it, expect, vi, beforeEach } from 'vitest';

const apiMock = {
  get: vi.fn(),
  put: vi.fn(),
};
const toastMock = vi.fn();
vi.mock('../api.js', () => ({ api: apiMock }));
vi.mock('../toast.js', () => ({ showToast: toastMock }));

describe('Batch 5.3 UI (r579): VM automatic snapshot schedule card', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="vm-snap-schedule-mount"></div>';
    apiMock.get.mockReset();
    apiMock.put.mockReset();
    toastMock.mockReset();
  });

  it('loads schedule from GET /api/vms/{id}/snapshot-schedule and saves updates via PUT', async () => {
    apiMock.get.mockResolvedValueOnce({ enabled: false, cadence: 'daily', keep: 7, quiesce: true });
    apiMock.put.mockResolvedValueOnce({ enabled: true, cadence: 'weekly', keep: 4, quiesce: true });

    const mount = document.getElementById('vm-snap-schedule-mount');
    const { mountVmSnapshotSchedule } = await import('../components/vm/snapshot-schedule-card.js');
    await mountVmSnapshotSchedule(mount, 'vm-1');

    expect(apiMock.get).toHaveBeenCalledWith('/api/vms/vm-1/snapshot-schedule');
    const enabled = /** @type {HTMLInputElement} */ (mount.querySelector('#vm-sched-enabled'));
    const cadence = /** @type {HTMLSelectElement} */ (mount.querySelector('#vm-sched-cadence'));
    const keep = /** @type {HTMLInputElement} */ (mount.querySelector('#vm-sched-keep'));
    const save = /** @type {HTMLButtonElement} */ (mount.querySelector('#btn-vm-sched-save'));

    enabled.checked = true;
    cadence.value = 'weekly';
    keep.value = '4';
    save.click();
    await new Promise((r) => setTimeout(r, 10));

    expect(apiMock.put).toHaveBeenCalledWith('/api/vms/vm-1/snapshot-schedule', {
      enabled: true,
      cadence: 'weekly',
      keep: 4,
      quiesce: true,
    });
    expect(toastMock).toHaveBeenCalled();
    expect(mount.textContent).toContain('On');
  });

  it('a schedule that cannot be read offers no Save (it would write defaults over it), and a save error is said', async () => {
    apiMock.get.mockRejectedValueOnce(new Error('offline'));
    apiMock.put.mockRejectedValueOnce(new Error('save failed'));
    const mount = document.getElementById('vm-snap-schedule-mount');
    const { mountVmSnapshotSchedule } = await import('../components/vm/snapshot-schedule-card.js');
    expect(await mountVmSnapshotSchedule(mount, 'vm-2')).toBeNull();
    expect(mount.querySelector('#btn-vm-sched-save')).toBeNull();
    expect(mount.textContent).toContain("Couldn't read this machine's snapshot schedule");
    apiMock.get.mockResolvedValueOnce({ enabled: true, cadence: 'hourly', keep: 3, quiesce: true });
    /** @type {HTMLButtonElement} */ (mount.querySelector('#btn-vm-sched-retry')).click();
    await new Promise((r) => setTimeout(r, 10));
    expect(/** @type {HTMLSelectElement} */ (mount.querySelector('#vm-sched-cadence')).value).toBe('hourly');

    const save = /** @type {HTMLButtonElement} */ (mount.querySelector('#btn-vm-sched-save'));
    save.click();
    await new Promise((r) => setTimeout(r, 10));
    expect(toastMock).toHaveBeenCalledWith('save failed', 'error');
    expect(save.disabled).toBe(false);
  });
});
