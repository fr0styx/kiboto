import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../api.js', () => ({ api: { post: vi.fn(), delete: vi.fn() } }));

import { transferCenter, taskLabel, taskStatus, formatDuration } from '../components/transfer-center.js';
import { showToast } from '../toast.js';
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';

const running = {
  id: 'a',
  status: 'running',
  action: 'copy',
  sources: ['/mnt/user/x', '/mnt/user/y'],
  destination: '/mnt/user/Movies',
  total_files: 40,
  processed_files: 12,
  total_bytes: 4 * 1024 ** 3,
  processed_bytes: 1024 ** 3,
  percent: 25,
  speed_bps: 50 * 1024 ** 2,
  eta_seconds: 80,
};

/** Presses a transfer's button as the ⇅ panel draws it (data-act, data-id). */
function press(act, id) {
  const btn = document.createElement('button');
  btn.dataset.act = act;
  btn.dataset.id = id;
  btn.addEventListener('click', (e) => transferCenter.onAction(e));
  document.body.append(btn);
  btn.click();
}

describe('transfer center', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    document.body.innerHTML = '';
    transferCenter.tasks.clear();
    transferCenter.watch.clear();
    showToast.mockClear();
    api.post.mockReset();
  });

  it('describes a running copy in words', () => {
    expect(taskLabel(running)).toBe('Copying 2 items to Movies');
    expect(taskLabel({ ...running, action: 'move' })).toBe('Moving 2 items to Movies');
    const s = taskStatus(running);
    expect(s).toContain('12 of 40 files');
    expect(s).toContain('1 GB of 4 GB');
    expect(s).toContain('1:20 left');
    expect(taskStatus({ ...running, total_files: 0, total_bytes: 0 })).toBe('Counting files… · 50 MB/s · 1:20 left');
    expect(taskStatus({ ...running, status: 'completed', result: { skipped: 3 } })).toBe('Done, 3 skipped');
    expect(taskStatus({ ...running, status: 'failed', error: 'disk full' })).toBe('Failed: disk full');
    expect(formatDuration(3725)).toBe('1:02:05');
  });

  it('starts a background transfer, pulses the ⇅ button if it takes a while, and reports the end', async () => {
    api.post.mockResolvedValue({ status: 'ok', task_id: 't1', task: { ...running, id: 't1', percent: 0 } });
    const refresh = vi.fn();
    KibotoEventBus.on('fm:refresh', refresh);
    const pulse = vi.fn();
    const opened = vi.fn();
    KibotoEventBus.on('jobs:pulse', pulse);
    KibotoEventBus.on('jobs:open', opened);
    const onDone = vi.fn();
    await transferCenter.startTransfer({
      sources: ['/mnt/user/x'],
      destinationDir: '/mnt/user/Movies',
      action: 'copy',
      onDone,
    });
    expect(api.post).toHaveBeenCalledWith('/api/fs/transfer/async', {
      sources: ['/mnt/user/x'],
      destination_dir: '/mnt/user/Movies',
      action: 'copy',
      collision_policy: 'merge',
    });
    expect(pulse).not.toHaveBeenCalled();
    vi.advanceTimersByTime(800);
    expect(pulse).toHaveBeenCalledTimes(1);
    expect(opened).not.toHaveBeenCalled(); // no window pops up by itself
    KibotoEventBus.off('jobs:pulse', pulse);
    KibotoEventBus.off('jobs:open', opened);

    expect(transferCenter.asJob(transferCenter.tasks.get('t1')).percent).toBe(25);

    transferCenter.update({ id: 't1', status: 'completed', percent: 100, result: { skipped: 0 } });
    expect(showToast).toHaveBeenCalledWith('Copying 2 items to Movies: done', 'success');
    expect(refresh).toHaveBeenCalled();
    expect(onDone).toHaveBeenCalled();
  });

  it('does not call for a look at quick operations', async () => {
    api.post.mockResolvedValue({ status: 'ok', task_id: 't2', task: { ...running, id: 't2' } });
    const pulse = vi.fn();
    KibotoEventBus.on('jobs:pulse', pulse);
    await transferCenter.startTransfer({ sources: ['/a'], destinationDir: '/b' });
    transferCenter.update({ id: 't2', status: 'completed', percent: 100 });
    vi.advanceTimersByTime(800);
    expect(pulse).not.toHaveBeenCalled();
    KibotoEventBus.off('jobs:pulse', pulse);
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('done'), 'success');
  });

  it('tracks browser-side work such as uploads, with cancel', () => {
    const cancel = vi.fn();
    const job = transferCenter.startLocal({
      kind: 'upload',
      label: 'Uploading 2 file(s) to Movies',
      totalFiles: 2,
      totalBytes: 2000,
      cancel,
    });
    job.progress({ files: 1, bytes: 1000, current: 'a.mkv' });
    const row = transferCenter.asJob(transferCenter.tasks.get(job.id));
    expect(row).toMatchObject({ kind: 'upload', mine: true, file: 'a.mkv', percent: 50, status: 'running' });
    expect(row.acts.map(([act]) => act)).toEqual(['cancel']);
    press('cancel', job.id);
    expect(cancel).toHaveBeenCalled();
    job.finish('failed', 'network error');
    expect(showToast).toHaveBeenCalledWith('Uploading 2 file(s) to Movies failed: network error', 'error');
  });

  it('pause and resume go to the server', async () => {
    api.post.mockResolvedValue({});
    transferCenter.update({ ...running, id: 't3' });
    expect(transferCenter.actsOf(transferCenter.tasks.get('t3')).map(([act]) => act)).toEqual(['pause', 'cancel']);
    press('pause', 't3');
    expect(api.post).toHaveBeenCalledWith('/api/fs/transfers/t3/pause', {});
  });
});
