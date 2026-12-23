/** lxcsec-2: a light machine's Screen connects with its password's permit (lxc-desktop.js lightPermit), and not at
 *  all when the password was not given; a full machine's console asks for none. */
import { beforeEach, expect, it, vi } from 'vitest';

const postSpy = vi.fn();

beforeEach(() => {
  vi.resetModules();
  postSpy.mockReset();
  postSpy.mockResolvedValue({ ticket: 't1' });
  vi.doMock('../api.js', () => ({ api: { post: postSpy, get: vi.fn().mockResolvedValue({}) } }));
  document.body.innerHTML = '<div id="vm-console-status-pill"></div><div id="vm-cli-output"></div>';
});

it('sends the permit with the ticket request of a light machine’s Screen', async () => {
  const { openVmConsole } = await import('../components/vm/console.js');
  const permit = vi.fn().mockResolvedValue('p1');
  openVmConsole('lxc-lab', 'lab', 'gui', { light: 'lab', permit });
  await vi.waitFor(() => expect(postSpy).toHaveBeenCalledWith('/api/containers/lab/screen/token', { permit: 'p1' }));
  expect(permit).toHaveBeenCalledTimes(1);
});

it('connects nothing when the password was not given', async () => {
  const { openVmConsole } = await import('../components/vm/console.js');
  const permit = vi.fn().mockResolvedValue(null);
  openVmConsole('lxc-lab', 'lab', 'gui', { light: 'lab', permit });
  await vi.waitFor(() => expect(permit).toHaveBeenCalled());
  await new Promise((r) => setTimeout(r, 0));
  expect(postSpy).not.toHaveBeenCalled();
});

it('asks no permit for a full machine’s console', async () => {
  const { openVmConsole } = await import('../components/vm/console.js');
  openVmConsole('vm_42-ok', 'Good VM', 'gui');
  await vi.waitFor(() => expect(postSpy).toHaveBeenCalledWith('/api/vms/vm_42-ok/console/token'));
});
