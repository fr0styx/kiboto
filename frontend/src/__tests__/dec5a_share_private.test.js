// A share made before FM-25a that opens people's private folders shows a warning and, for an
// administrator, two fixes; Kiboto keeps serving it until one is used.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import * as toast from '../toast.js';
import { fetchAndRenderNetworkShares, sharePrivateWarning } from '../components/chassis-visualizer.js';
import { askNarrow, askUnforce, sendSharePrivateFix } from '../components/share-private-fix.js';

const share = (name, extra = {}) => ({
  name,
  comment: '',
  security: 'private',
  export_smb: true,
  mountpoint: `/mnt/pool/${name}`,
  used_bytes: 0,
  free_bytes: 2000,
  total_bytes: 3000,
  used_pct: 0,
  ...extra,
});

afterEach(() => {
  document.body.innerHTML = '';
  delete (/** @type {any} */ (window).openFolderBrowser);
  vi.restoreAllMocks();
});

describe('a share that opens private folders', () => {
  it('warns everyone; only an administrator gets the fixes', () => {
    expect(sharePrivateWarning(share('media'), true)).toBe('');
    expect(sharePrivateWarning(share('media', { opens_private: [] }), true)).toBe('');
    const admin = document.createElement('div');
    admin.innerHTML = sharePrivateWarning(share('all', { opens_private: ['smb'] }), true);
    expect(admin.querySelector('.share-private')?.getAttribute('role')).toBe('alert');
    expect(admin.textContent).toContain('Kiboto keeps serving it as it is until it is fixed.');
    expect(admin.querySelector('.btn-share-private-narrow')?.getAttribute('data-path')).toBe('/mnt/pool/all');
    expect(admin.querySelector('.btn-share-private-unforce')).not.toBeNull();
    const viewer = document.createElement('div');
    viewer.innerHTML = sharePrivateWarning(share('all', { opens_private: ['nfs'] }), false);
    expect(viewer.querySelector('.share-private')).not.toBeNull();
    expect(viewer.querySelector('button')).toBeNull();
  });

  it('shows on the Shares page and goes once the share is fixed', async () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    let opens = ['smb', 'nfs'];
    vi.spyOn(api, 'get').mockImplementation((url) => {
      if (url === '/api/storage/shares')
        return Promise.resolve({ shares: [share('all', { opens_private: opens }), share('music')] });
      if (url === '/api/storage/platform')
        return Promise.resolve({ capabilities: { is_observer_mode: false, can_manage_shares: true } });
      return Promise.resolve({});
    });
    await fetchAndRenderNetworkShares(container);
    expect(container.querySelectorAll('.share-private')).toHaveLength(1);
    opens = [];
    await fetchAndRenderNetworkShares(container);
    expect(container.querySelectorAll('.share-private')).toHaveLength(0);
    opens = ['smb'];
    await fetchAndRenderNetworkShares(container);
    expect(container.querySelectorAll('.share-private')).toHaveLength(1);
  });
});

describe('the buttons on the card', () => {
  it('open the fixes for that share', async () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    vi.spyOn(api, 'get').mockImplementation((url) => {
      if (url === '/api/storage/shares') return Promise.resolve({ shares: [share('all', { opens_private: ['smb'] })] });
      if (url === '/api/storage/platform')
        return Promise.resolve({ capabilities: { is_observer_mode: false, can_manage_shares: true } });
      return Promise.resolve({});
    });
    const asked = vi.spyOn(toast, 'showConfirmToast').mockImplementation(() => {});
    const browse = vi.fn();
    /** @type {any} */ (window).openFolderBrowser = browse;
    await fetchAndRenderNetworkShares(container);
    /** @type {HTMLElement} */ (container.querySelector('.btn-share-private-unforce')).click();
    await vi.waitFor(() => expect(asked).toHaveBeenCalled());
    /** @type {HTMLElement} */ (container.querySelector('.btn-share-private-narrow')).click();
    await vi.waitFor(() => expect(browse).toHaveBeenCalledWith('/mnt/pool/all', expect.any(Function)));
  });
});

describe('the fixes', () => {
  it('unforce asks first, then sends and says the share is fixed', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({ opens_private: [] });
    const said = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    let confirm = () => {};
    vi.spyOn(toast, 'showConfirmToast').mockImplementation((_t, msg, ok) => {
      expect(msg).toContain('all');
      confirm = ok;
    });
    const done = vi.fn();
    askUnforce('all', done);
    expect(post).not.toHaveBeenCalled();
    await confirm();
    expect(post).toHaveBeenCalledWith('/api/storage/shares/all/private-fix', { action: 'unforce', path: '' });
    expect(done).toHaveBeenCalled();
    expect(said).toHaveBeenCalledWith('Share all no longer opens private folders.', 'success');
  });

  it('narrow picks a folder inside the share; a share still open or a refusal is said', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValueOnce({ opens_private: ['nfs'] });
    const said = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    expect(askNarrow('all', '/mnt/pool')).toBe(false);
    expect(said).toHaveBeenLastCalledWith('The folder picker is not available here.', 'error');
    let pick = async (_p) => {};
    /** @type {any} */ (window).openFolderBrowser = (start, cb) => {
      expect(start).toBe('/mnt/pool');
      pick = cb;
    };
    const done = vi.fn();
    expect(askNarrow('all', '/mnt/pool', done)).toBe(true);
    await pick('');
    expect(post).not.toHaveBeenCalled();
    await pick('/mnt/pool/media/');
    expect(post).toHaveBeenCalledWith('/api/storage/shares/all/private-fix', {
      action: 'narrow',
      path: '/mnt/pool/media',
    });
    expect(done).not.toHaveBeenCalled();
    expect(said).toHaveBeenLastCalledWith('Share all changed, but it still opens private folders.', 'error');
    post.mockRejectedValueOnce(new Error('Choose a folder inside the share’s own folder.'));
    expect(await sendSharePrivateFix('all', 'narrow', '/elsewhere')).toBe(false);
    post.mockRejectedValueOnce({});
    expect(await sendSharePrivateFix('all', 'unforce')).toBe(false);
    expect(said).toHaveBeenLastCalledWith("The share wasn't changed.", 'error');
  });
});
