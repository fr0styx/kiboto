import { describe, it, expect, vi, beforeEach } from 'vitest';

const apiMock = {
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
};
const showToast = vi.fn();

vi.mock('../api.js', () => ({ api: apiMock }));
vi.mock('../toast.js', () => ({ showToast }));
vi.mock('qrcode', () => ({
  default: { toString: vi.fn(async (text) => `<svg data-qr="${text}"></svg>`) },
}));

describe('Batch 6 (r606): Multi-app bundles & interactive Zero-VPN dialog', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiMock.get.mockReset();
    apiMock.post.mockReset();
    apiMock.put.mockReset();
    showToast.mockClear();
  });

  it('calls /bundles/{id}/prepare and passes full multi-app queue to onBundleSetup', async () => {
    const mount = document.createElement('div');
    document.body.append(mount);
    apiMock.get.mockResolvedValueOnce({
      bundles: [
        {
          id: 'private_drive',
          title: 'Private Drive',
          summary: 'Sync docs.',
          apps: ['nextcloud', 'syncthing'],
          recommended_share: 'Documents',
          uses_gpu: false,
          sso_apps: ['nextcloud'],
          sso_ready: true,
          installed: false,
        },
      ],
    });
    apiMock.post.mockResolvedValueOnce({
      ok: true,
      bundle_id: 'private_drive',
      recommended_share: 'Documents',
      share_created: true,
      missing_apps: ['nextcloud', 'syncthing'],
    });

    const onBundleSetup = vi.fn();
    const { loadConsumerBundles } = await import('../components/catalog-bundles.js');
    await loadConsumerBundles(mount, vi.fn(), onBundleSetup);

    expect(mount.textContent).toContain('One family sign-in ready');
    expect(mount.textContent).toContain('2 apps');
    expect(mount.textContent).toContain('nextcloud + syncthing');

    const btn = mount.querySelector('[data-bundle-deploy="nextcloud"]');
    expect(btn).toBeTruthy();
    btn.click();
    await new Promise((r) => setTimeout(r, 10));

    expect(apiMock.post).toHaveBeenCalledWith('/api/docker/catalog/bundles/private_drive/prepare', {});
    expect(onBundleSetup).toHaveBeenCalledWith(
      expect.objectContaining({
        bundleId: 'private_drive',
        apps: ['nextcloud', 'syncthing'],
      })
    );
  });

  it('renders QR code, Copy link, Enable Tailscale Funnel, and Install Cloudflare Tunnel buttons', async () => {
    const plan = {
      zero_cloud_relay: true,
      recommended: 'tailscale_funnel',
      apps: [{ id: 'family_portal', name: 'Family Portal', port: 8443 }],
      providers: [
        {
          id: 'tailscale_funnel',
          name: 'Tailscale Funnel',
          requires_domain: false,
          connected: true,
          ready: false,
          public_url: 'https://nas.tail123.ts.net:8443/portal',
          steps: ['Allow Funnel'],
        },
        {
          id: 'cloudflare_tunnel',
          name: 'Cloudflare Tunnel',
          requires_domain: true,
          connected: false,
          ready: false,
          public_url: '',
          steps: ['Create a tunnel'],
        },
      ],
    };
    apiMock.get.mockResolvedValue(plan);
    apiMock.put.mockResolvedValueOnce({ enabled: true });

    const writeText = vi.fn(async () => {});
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });

    const { openZeroVpnDialog } = await import('../components/zero-vpn-dialog.js');
    const dlg = await openZeroVpnDialog();

    // QR code hydrated
    const qr = dlg.querySelector('[data-zvpn-qr]');
    expect(qr?.innerHTML).toContain('data-qr="https://nas.tail123.ts.net:8443/portal"');

    // Copy link button
    dlg.querySelector('[data-zvpn-copy]')?.click();
    await new Promise((r) => setTimeout(r, 5));
    expect(writeText).toHaveBeenCalledWith('https://nas.tail123.ts.net:8443/portal');

    // Enable Tailscale Funnel button calls PUT /api/network/public-links
    dlg.querySelector('[data-zvpn-enable-funnel]')?.click();
    await new Promise((r) => setTimeout(r, 10));
    expect(apiMock.put).toHaveBeenCalledWith('/api/network/public-links', { enabled: true });

    // Install Cloudflare Tunnel button exists
    expect(dlg.querySelector('[data-zvpn-install-cf]')).toBeTruthy();
  });

  it('runBundleSetupQueue emits share/sequence toasts (no sign-in claim) and launches every app in order', async () => {
    const { runBundleSetupQueue } = await import('../components/catalog-bundles.js');
    const opened = [];
    const notices = [];
    const launched = await runBundleSetupQueue(
      {
        apps: ['nextcloud', 'syncthing'],
        prep: {
          share_created: true,
          recommended_share: 'Documents',
          sso_wired: ['nextcloud'], // an older server's answer: no toast says sign-in was prepared
        },
      },
      async (app) => opened.push(app),
      (msg, kind) => notices.push({ msg, kind })
    );
    expect(launched).toEqual(['nextcloud', 'syncthing']);
    expect(opened).toEqual(['nextcloud', 'syncthing']);
    expect(notices.length).toBe(2);
    expect(notices.some((n) => /sign-in/i.test(n.msg))).toBe(false);
  });

  it('waits for open #app-deploy-modal to hide between queued apps and handles Funnel error + CF install', async () => {
    const { runBundleSetupQueue } = await import('../components/catalog-bundles.js');
    const modal = document.createElement('div');
    modal.id = 'app-deploy-modal-overlay';
    modal.className = 'smart-modal-backdrop open';
    modal.style.display = 'flex';
    document.body.append(modal);
    const opened = [];
    const launched = await runBundleSetupQueue(
      { apps: ['nextcloud', 'syncthing'], prep: { recommended_share: 'Documents' } },
      async (app) => {
        opened.push(app);
        if (app === 'nextcloud') {
          setTimeout(() => {
            modal.classList.remove('open');
            modal.style.display = 'none';
          }, 10);
        }
      },
      vi.fn()
    );
    expect(launched).toEqual(['nextcloud', 'syncthing']);
    expect(opened).toEqual(['nextcloud', 'syncthing']);
    modal.remove();

    // Test zero-vpn-dialog Funnel enable error and Cloudflare install button
    const plan = {
      zero_cloud_relay: true,
      recommended: 'tailscale_funnel',
      apps: [],
      providers: [
        {
          id: 'tailscale_funnel',
          name: 'Tailscale Funnel',
          requires_domain: false,
          connected: true,
          ready: false,
          public_url: 'https://nas.tail123.ts.net:8443/portal',
          steps: ['Allow Funnel'],
        },
        {
          id: 'cloudflare_tunnel',
          name: 'Cloudflare Tunnel',
          requires_domain: true,
          connected: false,
          ready: false,
          public_url: '',
          steps: ['Create tunnel'],
        },
      ],
    };
    apiMock.get.mockResolvedValue(plan);
    apiMock.put.mockRejectedValueOnce(new Error('confirm required'));
    Object.defineProperty(navigator, 'clipboard', {
      value: {
        writeText: vi.fn(async () => {
          throw new Error('blocked');
        }),
      },
      configurable: true,
    });

    const { openZeroVpnDialog } = await import('../components/zero-vpn-dialog.js');
    const dlg = await openZeroVpnDialog();
    dlg.querySelector('[data-zvpn-copy]')?.click();
    await new Promise((r) => setTimeout(r, 5));
    dlg.querySelector('[data-zvpn-enable-funnel]')?.click();
    await new Promise((r) => setTimeout(r, 10));
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('confirm required'), 'error');

    dlg.querySelector('[data-zvpn-install-cf]')?.click();
    await new Promise((r) => setTimeout(r, 10));
    expect(document.getElementById('zero-vpn-wizard-dialog')).toBeNull();
  });
});
