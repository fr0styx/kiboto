import { it, expect, vi } from 'vitest';
import { bindInstallCheck, installCheckText, unconfirmedStart } from '../components/app-installs.js';

const result = (status) => ({
  overview: { state: 'running', running: true },
  condition: { health: status ? { status } : null },
});
it('only reports success for a running app with a passing check', () => {
  expect(installCheckText(result('healthy'))).toContain('passed');
  expect(installCheckText(result('starting'))).toContain('Still starting');
  expect(installCheckText(result('unhealthy'))).toContain('logs');
  expect(installCheckText(result(null))).toContain('without a health check');
  expect(installCheckText({ ...result('healthy'), overview: { state: 'exited', running: false } })).toContain('logs');
  expect(installCheckText(null)).toContain('Try again');
});
it('checks on demand, ignores late replies and recovers when checks fail', async () => {
  const box = document.createElement('div');
  box.innerHTML = '<span id="adm-success-msg"></span><button data-install-check></button>';
  const button = box.querySelector('button');
  let finish;
  const old = vi.fn(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      })
  );
  bindInstallCheck(box, 'old', old);
  expect(old).not.toHaveBeenCalled();
  button.click();
  expect(button.disabled).toBe(true);
  const get = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(result('healthy'));
  bindInstallCheck(box, 'new', get);
  button.click();
  await vi.waitFor(() => expect(box.textContent).toContain('Try again'));
  expect(get).toHaveBeenCalledWith('/api/docker/containers/new/details');
  finish(result('healthy'));
  await Promise.resolve();
  expect(box.textContent).toContain('Try again');
  button.click();
  await vi.waitFor(() => expect(box.textContent).toContain('passed'));
});

it('overrides an old success message if startup was not confirmed', () => {
  const event = { step: 'success', is_running: false, message: 'deployed and running successfully!' };
  expect(unconfirmedStart(event, 'Notes')).toContain('Notes is installed. Kiboto could not confirm');
  expect(unconfirmedStart({ ...event, is_running: true }, 'Notes')).toBe('');
  expect(unconfirmedStart({ ...event, step: 'error' }, 'Notes')).toBe('');
});
