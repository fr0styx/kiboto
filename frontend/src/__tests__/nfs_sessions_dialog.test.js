import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();

vi.mock('../api.js', () => ({
  api: {
    get: (...a) => apiGet(...a),
  },
}));

import { exportRuleSummary, openNfsSessionsDialog } from '../components/nfs-sessions-dialog.js';

const SAMPLE = {
  supported: true,
  export_count: 1,
  exports: [
    {
      path: '/mnt/storage/tank/media',
      client: '192.168.1.0/24',
      access: 'rw',
      sync: true,
      squash: 'all_squash',
      options: 'sync,rw,all_squash',
    },
  ],
  client_count: 2,
  clients: [
    {
      client_id: '1',
      address: '192.168.1.55:912',
      ip: '192.168.1.55',
      protocol: 'NFSv4.2',
      status: 'confirmed',
      name: 'Linux 6.12',
      open_states: 2,
    },
  ],
  v3_mounts: [{ client: '192.168.1.80', path: '/mnt/storage/tank/media', protocol: 'NFSv3' }],
};

describe('nfs-sessions-dialog', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
  });

  it('formats export rule summaries', () => {
    expect(exportRuleSummary(SAMPLE.exports[0])).toContain('Read/write');
    expect(exportRuleSummary({ client: '*', access: 'ro', sync: false, squash: 'root_squash' })).toContain('Read-only');
  });

  it('renders connected NFSv4/v3 clients and exports, refreshes, and closes', async () => {
    apiGet.mockResolvedValueOnce(SAMPLE);
    const dlg = await openNfsSessionsDialog();
    expect(dlg.textContent).toContain('192.168.1.55');
    expect(dlg.textContent).toContain('NFSv4.2');
    expect(dlg.textContent).toContain('192.168.1.80');
    expect(dlg.textContent).toContain('/mnt/storage/tank/media');

    apiGet.mockResolvedValueOnce({
      supported: true,
      export_count: 0,
      exports: [],
      client_count: 0,
      clients: [],
      v3_mounts: [],
    });
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#nfss-refresh')).click();
    await vi.waitFor(() => expect(dlg.textContent).toContain('No NFS clients are currently connected'));

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-nfss-close]')).click();
    expect(document.getElementById('nfs-sessions-dialog')).toBeNull();
  });

  it('handles unsupported hosts and errors cleanly', async () => {
    apiGet.mockResolvedValueOnce({ supported: false });
    const dlgU = await openNfsSessionsDialog();
    expect(dlgU.textContent).toContain('Kiboto OS runs the NFS server');
    /** @type {HTMLButtonElement} */ (dlgU.querySelector('[data-nfss-close]')).click();

    apiGet.mockRejectedValueOnce(new Error('rpc error'));
    const dlgErr = await openNfsSessionsDialog();
    expect(dlgErr.querySelector('#nfss-error')?.textContent).toContain('rpc error');
    /** @type {HTMLButtonElement} */ (dlgErr.querySelector('[data-nfss-close]')).click();
  });
});
