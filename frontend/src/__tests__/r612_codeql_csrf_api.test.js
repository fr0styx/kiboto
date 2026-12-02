import { describe, it, expect, vi, beforeEach } from 'vitest';

describe('Alert #715: same-origin API guard and VM console vmId validation', () => {
  beforeEach(() => {
    vi.resetModules();
    document.body.innerHTML = '<div id="vm-console-status-pill"></div><div id="vm-cli-output"></div>';
  });

  it('api.request rejects cross-origin and protocol-relative URLs', async () => {
    const fetchSpy = vi.fn();
    window.fetch = fetchSpy;
    const { api } = await import('../api.js');

    await expect(api.get('https://evil.example/steal')).rejects.toThrow(/Invalid API endpoint/);
    await expect(api.post('//evil.example/steal', {})).rejects.toThrow(/Invalid API endpoint/);
    await expect(api.get('api/no-leading-slash')).rejects.toThrow(/Invalid API endpoint/);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('openVmConsole rejects path-traversal vmId before requesting console token', async () => {
    const postSpy = vi.fn().mockResolvedValue({ ticket: 'tok' });
    vi.doMock('../api.js', () => ({
      api: { post: postSpy, get: vi.fn().mockResolvedValue({}) },
    }));
    const { openVmConsole } = await import('../components/vm/console.js');

    openVmConsole('../../system/reboot#', 'Evil VM', 'gui');
    await new Promise((r) => setTimeout(r, 20));
    expect(postSpy).not.toHaveBeenCalled();

    openVmConsole('../../system/reboot#', 'Evil VM', 'cli');
    await new Promise((r) => setTimeout(r, 20));
    expect(postSpy).not.toHaveBeenCalled();
  });

  it('openVmConsole sends encoded vmId for valid VM ids in both gui and cli modes', async () => {
    const postSpy = vi.fn().mockResolvedValue({ ticket: 't+1' });
    vi.doMock('../api.js', () => ({
      api: { post: postSpy, get: vi.fn().mockResolvedValue({}) },
    }));
    const { openVmConsole } = await import('../components/vm/console.js');

    openVmConsole('vm_42-ok', 'Good VM', 'gui');
    await new Promise((r) => setTimeout(r, 20));
    expect(postSpy).toHaveBeenCalledWith('/api/vms/vm_42-ok/console/token');

    postSpy.mockClear();
    openVmConsole('vm_42-ok', 'Good VM', 'cli');
    await new Promise((r) => setTimeout(r, 20));
    expect(postSpy).toHaveBeenCalledWith('/api/vms/vm_42-ok/console/token');
  });
});
