/** The console's "Remote desktop (RDP)" button (ADR 0017): shown when the server offers it, opens the window. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn().mockResolvedValue({}), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true), getToken: vi.fn(() => 'x') },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));
vi.mock('../components/vm/remote-desktop.js', () => ({ openRemoteDesktop: vi.fn() }));

import { api } from '../api.js';
import { openVmConsole, cancelConsoleReconnect } from '../components/vm/console.js';
import { openRemoteDesktop } from '../components/vm/remote-desktop.js';

describe('Remote desktop in the console', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.mocked(api.get).mockReset();
  });
  afterEach(() => cancelConsoleReconnect());

  it('stays hidden until the server says the service is on, then opens the window for that machine', async () => {
    vi.mocked(api.get).mockImplementation(async (url) => (url === '/api/vms/vr1/desktop' ? { service: true } : {}));
    openVmConsole('vr1', 'Win11', 'gui');
    const btn = /** @type {HTMLButtonElement} */ (document.getElementById('btn-vnc-rdp'));
    expect(btn.textContent.trim()).toBe('Remote desktop (RDP)');
    await vi.waitFor(() => expect(btn.hidden).toBe(false));
    btn.click();
    await vi.waitFor(() => expect(openRemoteDesktop).toHaveBeenCalledWith({ id: 'vr1', name: 'Win11' }));
  });

  it('is not offered when the service is off and the person may not turn it on', async () => {
    vi.mocked(api.get).mockResolvedValue({ service: false });
    openVmConsole('vr2', 'Box', 'gui');
    await vi.waitFor(() => expect(api.get).toHaveBeenCalledWith('/api/vms/vr2/desktop'));
    expect(document.getElementById('btn-vnc-rdp').hidden).toBe(true);
  });
});
