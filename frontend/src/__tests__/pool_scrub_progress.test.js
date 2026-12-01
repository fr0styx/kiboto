import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

vi.mock('../api.js', () => ({ api: { get: vi.fn() } }));

import { api } from '../api.js';

const JOBS = {
  active: [
    { id: 'storage:check:tank', title: 'Checking tank for errors', percent: 29.63, detail: 'About 2 minutes left' },
    { id: 'storage:parity', title: 'Parity check', percent: 140, detail: '0 errors found so far' },
    { id: 'storage:check:fast', title: 'Rebuilding fast' },
    { id: 'transfer:t1', title: 'Copy', percent: 10 },
    { id: 7 },
  ],
};

async function fresh() {
  vi.resetModules();
  return import('../components/pool-scrub-progress.js');
}

function cards(...ids) {
  const root = document.createElement('div');
  root.innerHTML = ids.map((id) => `<div class="pool-scrub-progress" data-pool-id="${id}" hidden></div>`).join('');
  document.body.append(root);
  return root;
}

describe('a pool check on its card', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    api.get.mockReset();
    document.body.innerHTML = '';
  });
  afterEach(() => vi.useRealTimers());

  it('reads the pools’ checks from the jobs, the parity check as the array’s', async () => {
    const { checksOf } = await fresh();
    const got = checksOf(JOBS);
    expect(Object.keys(got).sort()).toEqual(['fast', 'tank', 'unraid_array']);
    expect(got.tank).toEqual({ percent: 29.63, title: 'Checking tank for errors', detail: 'About 2 minutes left' });
    expect(got.unraid_array.percent).toBe(100);
    expect(got.fast.percent).toBeNull();
    expect(checksOf(null)).toEqual({});
    const named = checksOf({
      active: [
        {
          id: 'storage:check:tank',
          title_id: 'jobs.t.scrub_pool',
          title: 'Checking tank for errors',
          title_params: { pool: 'tank' },
          detail_id: 'jobs.d.minutes_left',
          detail: 'About 3 minutes left',
          detail_params: { n: 3 },
        },
      ],
    });
    expect(named.tank.title).toContain('tank');
    expect(named.tank.detail).toContain('3');
  });

  it('shows the bar on the pool that is checked and nothing on the others', async () => {
    api.get.mockResolvedValue(JOBS);
    const m = await fresh();
    const root = cards('tank', 'fast', 'cold');
    m.watch(root);
    await vi.advanceTimersByTimeAsync(0);
    const [tank, fast, cold] = root.querySelectorAll('.pool-scrub-progress');
    expect(tank.hidden).toBe(false);
    expect(tank.querySelector('.pool-scrub-text').textContent).toContain('Checking tank for errors');
    expect(tank.querySelector('.pool-scrub-text').textContent).toContain('About 2 minutes left');
    const bar = tank.querySelector('[role="progressbar"]');
    expect(bar.getAttribute('aria-valuenow')).toBe('30');
    expect(bar.querySelector('.jobs-bar-fill').style.width).toBe('29.63%');
    expect(fast.querySelector('.jobs-bar-fill').classList.contains('is-indeterminate')).toBe(true);
    expect(fast.querySelector('[role="progressbar"]').hasAttribute('aria-valuenow')).toBe(false);
    expect(cold.hidden).toBe(true);
    m.stop();
  });

  it('asks again while a check runs and stops once nothing runs for a while', async () => {
    api.get.mockResolvedValueOnce(JOBS).mockResolvedValue({ active: [] });
    const m = await fresh();
    const root = cards('tank');
    m.watch(root);
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(5000 * 5);
    const calls = api.get.mock.calls.length;
    expect(calls).toBe(4); // the first answer and three quiet ones
    expect(root.querySelector('.pool-scrub-progress').hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(5000 * 3);
    expect(api.get.mock.calls.length).toBe(calls);
  });

  it('stops when the page went, and a failed read keeps what was shown', async () => {
    api.get.mockResolvedValueOnce(JOBS).mockRejectedValueOnce(new Error('offline')).mockResolvedValue(JOBS);
    const m = await fresh();
    const root = cards('tank');
    m.watch(root);
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(5000);
    expect(root.querySelector('.pool-scrub-progress').hidden).toBe(false);
    root.remove();
    await vi.advanceTimersByTimeAsync(5000);
    const calls = api.get.mock.calls.length;
    await vi.advanceTimersByTimeAsync(5000 * 3);
    expect(api.get.mock.calls.length).toBe(calls);
  });

  it('a redraw paints at once and looks for a check at most every half minute', async () => {
    api.get.mockResolvedValue({ active: [] });
    const m = await fresh();
    m.paint(); // nothing to paint yet
    const root = cards('tank');
    m.refresh(root);
    await vi.advanceTimersByTimeAsync(5000 * 3);
    expect(api.get).toHaveBeenCalledTimes(3);
    m.refresh(root);
    expect(api.get).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(31000);
    m.refresh(root);
    await vi.advanceTimersByTimeAsync(0);
    expect(api.get).toHaveBeenCalledTimes(4);
    m.watch(root); // already watching: no second timer
    m.stop();
    m.stop();
  });
});

describe('the Jobs window', () => {
  it('has the title bar of the regular windows', () => {
    const css = readFileSync(resolve(__dirname, '../styles/19-management-window.css'), 'utf8');
    const rule = css.match(/\.management-window-header,\s*\.jobs-centre-window \.os-window-header \{([^}]*)\}/)[1];
    expect(rule).toContain('min-height: 52px');
    expect(rule).toContain('padding: 12px 18px');
    const title = css.match(/\.mgmt-header-title,\s*\.jobs-centre-window \.os-window-title \{([^}]*)\}/)[1];
    expect(title).toContain('font-size: 14px');
    expect(title).toContain('font-weight: 800');
  });
});
