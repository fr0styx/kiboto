import { it, expect, vi, afterEach } from 'vitest';
import { AppUpdateRun, updateStage } from '../components/apps-progress.js';
import { api } from '../api.js';

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});
const start = () => new AppUpdateRun([{ name: 'alpha' }], vi.fn());
it('measures only when there is a valid total, and keeps slow-storage advice', () => {
  const stage = (detail_id, detail_params = {}) => updateStage({ detail_id, detail_params, percent: 8 });
  expect(stage('jobs.d.app_copy_first').phase).toBe(1);
  expect(
    stage('jobs.d.app_copy_asleep', { done_bytes: 2048, slow_id: 'jobs.d.slow_parity', slow: 'Slow' }).note
  ).toContain('2 KB copied');
  expect(stage('jobs.d.app_copy_sofar', { done_bytes: 5, total_bytes: 0 }).fraction).toBeNull();
  expect(stage('jobs.d.apply_getting').fraction).toBeUndefined();
  expect(stage('appact.restart_doing').phase).toBe(3);
  expect(stage('jobs.d.app_checking', { duration: 60, elapsed: 12 }).note).toContain('12 of 60 s');
  expect(stage('jobs.d.app_checking').note).toContain('health check');
  expect(stage('jobs.d.app_restoring').text).toContain('Restoring');
  expect(stage('jobs.d.app_going_back').text).toContain('Restoring');
  expect(stage('jobs.d.app_updating').phase).toBe(0);
});
it('does not report an incomplete or failed restore as success', async () => {
  const run = start();
  const error = (body) => Promise.reject({ error: 'update_rolled_back', body });
  await run.single(() => error({ data_back: true, stuck: [] }));
  expect(run.items.get('alpha').status).toBe('rolled_back');
  await run.single(() => error({ data_back: false, data_kept_in: '', stuck: [] }));
  expect(run.items.get('alpha').status).toBe('rolled_back');
  await run.single(() => error({ data_back: false, data_kept_in: 'copy' }));
  expect(run.items.get('alpha').status).toBe('failed');
  await run.single(() => error({ data_back: false }));
  expect(run.items.get('alpha').status).toBe('failed');
  await run.single(() => Promise.reject(new Error('Backup failed')));
  expect(run.items.get('alpha').text).toBe('Backup failed');
  await run.single(() => Promise.resolve({ skipped: [{ source: 'media', why: 'shared_folder' }] }));
  expect(run.items.get('alpha').text).toContain('media');
});
it('recovers the exact running job after a lost response without resending', async () => {
  vi.useFakeTimers();
  const run = start();
  const send = vi.fn().mockRejectedValue({ status: 0, error: 'timeout' });
  vi.spyOn(api, 'get')
    .mockResolvedValueOnce({
      active: [
        { id: 'other', kind: 'app_update', title_params: { name: 'another' } },
        {
          id: 'j1',
          kind: 'app_update',
          title_params: { name: 'alpha' },
          status: 'running',
          detail_id: 'jobs.d.app_checking',
        },
      ],
    })
    .mockResolvedValue({
      history: [
        { id: 'other', status: 'error' },
        { id: 'j1', status: 'done' },
      ],
    });
  const done = run.single(send);
  await vi.advanceTimersByTimeAsync(1250);
  await done;
  expect(run.items.get('alpha').status).toBe('updated');
  expect(send).toHaveBeenCalledOnce();
  expect(vi.getTimerCount()).toBe(0);
});
it('does not use an older success by name for an unknown result', async () => {
  vi.useFakeTimers();
  const run = start();
  vi.spyOn(api, 'get').mockResolvedValue({ history: [{ id: 'old', title_params: { name: 'alpha' }, status: 'done' }] });
  const done = run.follow();
  await vi.advanceTimersByTimeAsync(3000);
  await done;
  expect(run.items.get('alpha').status).toBe('unknown');
});
it('redraws once for a group of changes and ignores an identical sample', async () => {
  const redraw = vi.fn();
  const run = new AppUpdateRun([{ name: 'alpha' }, { name: 'beta' }], redraw);
  const stage = { status: 'running', phase: 2, text: 'Downloading' };
  run.set('alpha', stage);
  run.set('beta', stage);
  await Promise.resolve();
  expect(redraw).toHaveBeenCalledOnce();
  run.set('alpha', { ...stage });
  await Promise.resolve();
  expect(redraw).toHaveBeenCalledOnce();
});
it('matches the active project in a batch and preserves separate outcomes', async () => {
  vi.useFakeTimers();
  const run = new AppUpdateRun([{ name: 'web', stack: 'shop' }, { name: 'other' }], vi.fn());
  let finished = false;
  vi.spyOn(api, 'get').mockImplementation(async (url) =>
    url === '/api/jobs'
      ? { active: [{ id: 'j', detail_id: 'jobs.d.apply_getting', detail_params: { update_app: 'shop' } }] }
      : {
          finished,
          apps: finished
            ? [
                { app: 'shop', status: 'failed', reason: 'port in use' },
                { app: 'other', status: 'skipped', reason: 'password' },
              ]
            : [{ app: 'shop', status: 'waiting' }],
        }
  );
  const end = run.batch({ job_id: 'j' });
  await vi.advanceTimersByTimeAsync(30);
  expect(run.items.get('web').phase).toBe(2);
  expect(run.items.get('other').status).toBe('waiting');
  finished = true;
  await vi.advanceTimersByTimeAsync(1550);
  await end;
  expect(run.items.get('web').text).toContain('port in use');
  expect(run.items.get('other').status).toBe('skipped');
});
