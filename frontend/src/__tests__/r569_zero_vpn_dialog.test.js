import { describe, it, expect, vi, beforeEach } from 'vitest';

const apiMock = {
  get: vi.fn(),
  post: vi.fn(),
};
vi.mock('../api.js', () => ({ api: apiMock }));

const SAMPLE_PLAN = {
  zero_cloud_relay: true,
  recommended: 'tailscale_funnel',
  apps: [
    { id: 'family_portal', name: 'Family Portal & Files', port: 8082, always_available: true },
    { id: 'immich', name: 'Immich', port: 2283, always_available: false },
  ],
  providers: [
    {
      id: 'tailscale_funnel',
      name: 'Tailscale Funnel',
      requires_domain: false,
      requires_client_vpn: false,
      installed: true,
      connected: true,
      public_url: 'https://nas.tailnet.ts.net',
      ready: true,
      steps: ['Enable MagicDNS', 'Run tailscale funnel --bg 8082'],
    },
    {
      id: 'cloudflare_tunnel',
      name: 'Cloudflare Tunnel',
      requires_domain: true,
      requires_client_vpn: false,
      installed: false,
      connected: false,
      public_url: '',
      ready: false,
      steps: ['Create a tunnel in Cloudflare Zero Trust'],
    },
  ],
};

describe('Batch 4.2b (r569): Zero-VPN Family Remote Access Wizard', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiMock.get.mockReset();
    apiMock.post.mockReset();
  });

  it('opens wizard dialog, loads GET /api/network/zero-vpn/plan, refreshes, and closes', async () => {
    apiMock.get.mockResolvedValue(SAMPLE_PLAN);
    const { openZeroVpnDialog } = await import('../components/zero-vpn-dialog.js');
    const dlg = await openZeroVpnDialog();

    expect(apiMock.get).toHaveBeenCalledWith('/api/network/zero-vpn/plan');
    expect(dlg.textContent).toContain('Tailscale Funnel');
    expect(dlg.textContent).toContain('Cloudflare Tunnel');
    expect(dlg.textContent).toContain('https://nas.tailnet.ts.net');
    expect(dlg.textContent).toContain('Family Portal & Files :8082');
    expect(dlg.textContent).toContain('Recommended');

    const refreshBtn = /** @type {HTMLButtonElement} */ (dlg.querySelector('#zvpn-refresh'));
    refreshBtn.click();
    await Promise.resolve();
    expect(apiMock.get).toHaveBeenCalledTimes(2);

    const closeBtn = /** @type {HTMLButtonElement} */ (dlg.querySelector('#zvpn-close'));
    closeBtn.click();
    expect(document.getElementById('zero-vpn-wizard-dialog')).toBeNull();
  });

  it('renders an alert when loading the zero-VPN plan fails', async () => {
    apiMock.get.mockRejectedValueOnce(new Error('network down'));
    const { openZeroVpnDialog } = await import('../components/zero-vpn-dialog.js');
    const dlg = await openZeroVpnDialog();
    const err = dlg.querySelector('[role="alert"]');
    expect(err?.textContent).toContain('network down');
    dlg.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(document.getElementById('zero-vpn-wizard-dialog')).toBeNull();
  });

  it('surfaces the Family access (no VPN) trigger button on the remote-access card', async () => {
    apiMock.get
      .mockResolvedValueOnce({ state: 'Stopped', addresses: {} })
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce(SAMPLE_PLAN);
    const card = document.createElement('div');
    document.body.append(card);
    const { renderRemoteAccess } = await import('../components/remote-access.js');
    await renderRemoteAccess(card);
    const btn = /** @type {HTMLButtonElement} */ (card.querySelector('#btn-zero-vpn-wizard'));
    expect(btn).toBeTruthy();
    btn.click();
    await new Promise((r) => setTimeout(r, 20));
    expect(document.getElementById('zero-vpn-wizard-dialog')).toBeTruthy();
  });
});
