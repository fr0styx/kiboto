import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../api.js';
import * as toast from '../toast.js';
import { initUpsDrawerControls } from '../components/management/ups.js';

vi.mock('../toast.js', () => ({ showConfirmToast: vi.fn(), showToast: vi.fn() }));

afterEach(() => {
  document.body.replaceChildren();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

it.each([true, false])('waits for practice acceptance before announcing the result (%s)', async (accepted) => {
  document.body.innerHTML = '<button id="btn-ups-simulate">Start</button>';
  vi.spyOn(api, 'get').mockResolvedValue({});
  const post = vi.spyOn(api, 'post').mockResolvedValue({ simulation_active: accepted });
  await initUpsDrawerControls();
  document.getElementById('btn-ups-simulate')?.click();
  const confirm = vi.mocked(toast.showConfirmToast).mock.calls[0][2];
  const done = confirm();
  expect(post).toHaveBeenCalledWith('/api/ups/simulate', { duration_sec: 15 });
  expect(toast.showToast).not.toHaveBeenCalledWith(expect.stringContaining('Practice run started'), 'info');
  await done;
  if (accepted) expect(toast.showToast).toHaveBeenCalledWith('Practice run started: 15 seconds.', 'info');
  else {
    expect(toast.showToast).toHaveBeenCalledWith('The practice run did not start: On battery', 'warning');
    expect(toast.showToast).not.toHaveBeenCalledWith(expect.stringContaining('Practice run started'), 'info');
  }
});
