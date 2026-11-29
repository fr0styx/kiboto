import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const showToast = vi.fn();

vi.mock('../api.js', () => ({
  api: {
    get: (...a) => apiGet(...a),
    post: (...a) => apiPost(...a),
  },
}));
vi.mock('../toast.js', () => ({
  showToast: (...a) => showToast(...a),
}));

import { openSmbSessionsDialog, sessionSecurityLabel } from '../components/smb-sessions-dialog.js';

const SAMPLE = {
  supported: true,
  editable: true,
  version: '4.22.11',
  session_count: 1,
  open_file_count: 1,
  sessions: [
    {
      session_id: '1001',
      pid: 21853,
      username: 'alice',
      client_ip: '192.168.1.42',
      protocol: 'SMB3_11',
      encrypted: true,
      encryption_cipher: 'AES-128-GCM',
      signed: true,
      shares: ['photos'],
      open_file_count: 1,
      open_files: ['trip/img01.jpg'],
      connected_at: '2026-11-28T21:50:26Z',
    },
  ],
  open_files: [],
};

describe('smb-sessions-dialog', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    document.body.innerHTML = '';
    apiGet.mockReset();
    apiPost.mockReset();
    showToast.mockReset();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('formats session security labels', () => {
    expect(sessionSecurityLabel({ protocol: 'SMB3_11', encrypted: true, encryption_cipher: 'AES-128-GCM' })).toContain(
      'AES-128-GCM'
    );
    expect(sessionSecurityLabel({ protocol: 'SMB3_11', encrypted: true, encryption_cipher: '' })).toContain(
      'Encrypted'
    );
    expect(sessionSecurityLabel({ protocol: 'SMB3_02', encrypted: false, signed: true })).toContain('Signed');
    expect(sessionSecurityLabel({ protocol: 'SMB2_10', encrypted: false, signed: false })).toContain('Unencrypted');
  });

  it('lists active sessions, refreshes, and disconnects a client', async () => {
    apiGet.mockResolvedValueOnce(SAMPLE);
    apiPost.mockResolvedValueOnce({ ...SAMPLE, session_count: 0, open_file_count: 0, sessions: [] });

    const dlg = await openSmbSessionsDialog();
    expect(dlg.textContent).toContain('alice');
    expect(dlg.textContent).toContain('192.168.1.42');
    expect(dlg.textContent).toContain('photos');
    expect(dlg.textContent).toContain('trip/img01.jpg');

    const kick = /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-smbs-kick="21853"]'));
    kick.click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/samba/sessions/21853/disconnect', {}));
    expect(showToast).toHaveBeenCalled();
    expect(dlg.textContent).toContain('No clients are currently connected');

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-smbs-close]')).click();
    expect(document.getElementById('smb-sessions-dialog')).toBeNull();
  });

  it('handles unsupported hosts and API errors gracefully', async () => {
    apiGet.mockResolvedValueOnce({ supported: false, editable: false, sessions: [] });
    const dlgU = await openSmbSessionsDialog();
    expect(dlgU.textContent).toContain('only available when Kiboto manages Samba');
    /** @type {HTMLButtonElement} */ (dlgU.querySelector('[data-smbs-close]')).click();

    apiGet.mockRejectedValueOnce(new Error('door offline'));
    const dlgErr = await openSmbSessionsDialog();
    expect(dlgErr.querySelector('#smbs-error')?.textContent).toContain('door offline');
    /** @type {HTMLButtonElement} */ (dlgErr.querySelector('[data-smbs-close]')).click();
  });
});
