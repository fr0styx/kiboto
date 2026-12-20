import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));

import { api } from '../api.js';
import { encryptedShareRow, onEncryptedButton } from '../components/encrypted-share.js';
import { shareProtocolTags } from '../components/chassis-visualizer.js';

const flush = () => new Promise((r) => setTimeout(r, 0));
const ZFS = { engine: 'zfs', unlocked: true, nfs: true, snapshots: true, recovery: true };

function card(s) {
  const el = document.createElement('div');
  el.innerHTML = String(encryptedShareRow(s));
  document.body.append(el);
  return el;
}

function submit(dlg, values) {
  for (const [name, value] of Object.entries(values)) dlg.querySelector(`[name="${name}"]`).value = value;
  dlg.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
}

describe('a shared folder encrypted by ZFS, on its card', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('says ZFS keeps snapshots and NFS, and offers a new recovery key', () => {
    const el = card({ name: 'Vault', encryption: ZFS });
    expect(el.textContent).toMatch(/Encrypted by ZFS/);
    expect(el.textContent).not.toMatch(/SMB only/);
    expect(el.querySelector('[data-enc="recovery"]')).not.toBe(null);
    const other = card({ name: 'Den', encryption: { unlocked: true } });
    expect(other.querySelector('[data-enc="recovery"]')).toBe(null);
    expect(other.textContent).toMatch(/SMB only/);
  });

  it('makes a new recovery key with the password and shows it once', async () => {
    const el = card({ name: 'Vault', encryption: ZFS });
    const done = vi.fn();
    const dlg = onEncryptedButton(el.querySelector('[data-enc="recovery"]'), done);
    api.post.mockRejectedValueOnce(new Error('That password or recovery key does not open this folder.'));
    submit(dlg, { secret: 'wrong' });
    await flush();
    expect(dlg.querySelector('.fw-error').hidden).toBe(false);
    expect(document.getElementById('encshare-key')).toBe(null);
    api.post.mockResolvedValueOnce({ recovery_key: 'NEWK-EYNE-WKEY' });
    submit(dlg, { secret: 'correct horse battery staple' });
    await flush();
    expect(api.post).toHaveBeenLastCalledWith('/api/storage/shares/Vault/recovery-key', {
      secret: 'correct horse battery staple',
    });
    expect(done).toHaveBeenCalled();
    expect(document.getElementById('encshare-recovery')).toBe(null);
    expect(document.getElementById('encshare-key').textContent).toMatch(/NEWK-EYNE-WKEY/);
  });

  it('does not call NFS off for SMB only when ZFS encrypts the folder', () => {
    const tags = (enc) =>
      String(shareProtocolTags({ name: 'Vault', export_smb: true, export_nfs: false, encryption: enc }));
    expect(tags(ZFS)).not.toMatch(/SMB only/);
    expect(tags({ unlocked: true })).toMatch(/SMB only/);
  });
});
