import { describe, it, expect, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn() } }));

describe('Family access without a VPN: steps in the reader’s language', () => {
  it('shows each step from its message key, with its values filled in', async () => {
    const { renderZeroVpnPlanHtml } = await import('../components/zero-vpn-dialog.js');
    const out = String(
      renderZeroVpnPlanHtml({
        recommended: 'tailscale_funnel',
        apps: [],
        providers: [
          {
            id: 'tailscale_funnel',
            name: 'Tailscale Funnel',
            ready: false,
            steps: ['fallback text'],
            step_keys: [{ key: 'zvpn.ts_portal', text: 'fallback text', params: { port: 8443 } }],
          },
        ],
      })
    );
    expect(out).toContain('port 8443');
    expect(out).toContain('its own page stays private');
    expect(out).not.toContain('fallback text');
  });

  it('falls back to the English text for a key it does not know', async () => {
    const { renderZeroVpnPlanHtml } = await import('../components/zero-vpn-dialog.js');
    const out = String(
      renderZeroVpnPlanHtml({
        providers: [
          { id: 'x', name: 'X', steps: ['s'], step_keys: [{ key: 'zvpn.no_such_key', text: 'Plain words' }] },
        ],
      })
    );
    expect(out).toContain('Plain words');
  });
});
