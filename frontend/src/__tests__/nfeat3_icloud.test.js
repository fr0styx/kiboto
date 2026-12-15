/** NFEAT-3 / D14, filescv-e: "Bring photos home" straight from iCloud Photos (sign in, Apple's code, where to). */
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { openICloudPhotos, openBringHome, lastDownloadText } = await import('../components/photo-import.js');

const q = (s) => /** @type {any} */ (document.querySelector(s));
const text = (s) => q(s)?.textContent.replace(/\s+/g, ' ').trim();
const OUT = { signed_in: false, apple_id: '', needs_code: false, downloading: false, last_download: null, error: '' };
const READY = { ...OUT, signed_in: true, apple_id: 'ana@example.com' };
const ROOTS = { home: { path: '/mnt/user/homes/ana', space: { free: 5 * 1024 ** 3 } } };

function serve(status, roots = ROOTS) {
  return vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === '/api/fs/roots') return roots;
    if (status instanceof Error) throw status;
    return status;
  });
}

function type(input, value) {
  input.value = value;
  input.dispatchEvent(new Event('input'));
}

describe('bring photos home straight from iCloud Photos', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    delete (/** @type {any} */ (window).openFolderBrowser);
    document.body.innerHTML = '';
  });

  it('signs in, takes the six-digit code and starts the download into the folder', async () => {
    serve(OUT);
    const post = vi.spyOn(api, 'post').mockImplementation(async (url) => {
      if (url.endsWith('/sign-in')) return { ...OUT, apple_id: 'ana@example.com', needs_code: true };
      if (url.endsWith('/code')) return READY;
      return { status: 'started', job_id: 'job:1' };
    });
    await openICloudPhotos('/mnt/user/Photos');
    expect(text('.phi-sub')).toBe('Straight from iCloud Photos');
    expect(text('.phi-step.is-now')).toBe('2 Sign in');
    expect(document.activeElement).toBe(q('#ic-id'));
    expect(text('.phi-lock')).toBe('Your Apple password is used for this sign-in only. Kiboto does not keep it.');
    q('#ic-id').value = ' ana@example.com ';
    q('#ic-pw').value = 'not-kept';
    q('#ic-pw').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    await vi.waitFor(() => expect(q('#ic-code')).toBeTruthy());
    expect(post).toHaveBeenCalledWith('/api/media/icloud/sign-in', {
      apple_id: 'ana@example.com',
      password: 'not-kept',
    });
    expect(q('#ic-pw')).toBeNull(); // the password leaves the page with its step
    expect(text('.phi-apple b')).toBe('ana@example.com');
    expect(text('.phi-lock')).toBe('Your Apple password was used for this sign-in only. Kiboto does not keep it.');
    expect(text('.phi-warn')).toMatch(/^Advanced Data Protection on\?/);
    const boxes = () => [...document.querySelectorAll('.phi-box')];
    expect(boxes()).toHaveLength(6);
    type(q('#ic-code'), '48 1a0');
    expect(boxes().map((b) => b.textContent)).toEqual(['4', '8', '1', '0', '', '']);
    expect(boxes()[4].classList.contains('is-now')).toBe(true);
    expect(q('#ic-verify').disabled).toBe(true);
    q('#ic-code').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    expect(post).not.toHaveBeenCalledWith('/api/media/icloud/code', expect.anything());
    type(q('#ic-code'), '4810229');
    expect(q('#ic-code').value).toBe('481022');
    q('#ic-verify').click();
    await vi.waitFor(() => expect(q('#phi-start')).toBeTruthy());
    expect(post).toHaveBeenCalledWith('/api/media/icloud/code', { code: '481022' });
    expect(text('.phi-apple b')).toBe('Signed in as ana@example.com.');
    expect(text('#phi-dest')).toBe('/mnt/user/Photos');
    expect(text('#phi-space')).toBe(''); // no reading for that place
    expect(text('.phi-promises')).toMatch(/^Photos brought home before are not downloaded again\./);
    q('#phi-start').click();
    await vi.waitFor(() => expect(q('#modal-photo-import')).toBeNull());
    expect(post).toHaveBeenLastCalledWith('/api/media/icloud/download', { destination: '/mnt/user/Photos' });
  });

  it('clears a refused password, says why, and asks again after Apple ends the session', async () => {
    serve({ ...OUT, apple_id: 'ana@example.com', error: 'Apple asks for a new sign-in.' });
    vi.spyOn(api, 'post').mockRejectedValue(new Error("Apple didn't accept that Apple ID and password."));
    await openICloudPhotos('/mnt/user/Photos');
    expect(text('.phi-found')).toBe('Apple asks you to sign in again.');
    expect(q('#ic-id').value).toBe('ana@example.com');
    expect(document.activeElement).toBe(q('#ic-pw'));
    q('#ic-pw').value = 'wrong';
    q('#ic-sign-in').click();
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith("Apple didn't accept that Apple ID and password.", 'error')
    );
    expect(q('#ic-pw').value).toBe('');
    expect(q('#ic-sign-in').disabled).toBe(false);
  });

  it('shows the last download and a running one, picks a folder, signs out', async () => {
    serve({ ...READY, downloading: true, last_download: { at: 1700000000, imported: 5, duplicates: 2 } });
    vi.spyOn(api, 'delete').mockResolvedValue(OUT);
    await openICloudPhotos('/mnt/user/Photos');
    expect(q('#phi-start').disabled).toBe(true);
    expect(q('#phi-start').title).toBe('A download is running. You can follow it in Jobs.');
    expect(text('#ic-last')).toMatch(/: 5 brought home, 2 already there\.$/);
    /** @type {any} */ (window).openFolderBrowser = vi.fn((start, cb) => cb('/mnt/user/homes/ana/Pictures'));
    q('#phi-browse').click();
    expect(text('#phi-dest')).toBe('My files › Pictures');
    expect(text('#phi-space')).toBe('5 GB free');
    q('#ic-sign-out').click();
    await vi.waitFor(() => expect(q('#ic-id')).toBeTruthy());
    expect(lastDownloadText(null)).toBe('');
    vi.spyOn(api, 'delete').mockRejectedValue(new Error('Busy'));
    serve(READY);
    await openICloudPhotos('/x');
    q('#ic-sign-out').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Busy', 'error'));
  });

  it('a wrong code keeps the code step; Change goes back to the sign-in; a failed load says why; Esc closes', async () => {
    serve({ ...OUT, apple_id: 'ana@example.com', needs_code: true });
    vi.spyOn(api, 'post').mockRejectedValue(new Error("That code didn't work."));
    await openICloudPhotos('/x');
    type(q('#ic-code'), '111111');
    q('#ic-code').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith("That code didn't work.", 'error'));
    expect(q('#ic-verify').disabled).toBe(false);
    q('#ic-change').click();
    expect(q('#ic-id').value).toBe('ana@example.com');
    q('#modal-photo-import').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(q('#modal-photo-import')).toBeNull();
    serve(new Error('Forbidden'));
    await openICloudPhotos('/x');
    expect(text('.phi-found')).toBe('Forbidden');
    q('#phi-back').click();
    expect(q('input[value="direct"]').checked).toBe(true);
    q('#phi-close').click();
    expect(q('#modal-photo-import')).toBeNull();
  });

  it('from step 1, the photos go to My files › Photos unless another folder is chosen', async () => {
    serve(READY);
    await openBringHome();
    const direct = q('input[value="direct"]');
    direct.checked = true;
    direct.dispatchEvent(new Event('change'));
    expect(q('#phi-next').disabled).toBe(false);
    q('#phi-next').click();
    await vi.waitFor(() => expect(q('#phi-start')).toBeTruthy());
    expect(text('#phi-dest')).toBe('My files › Photos');
    expect(q('.phi-tile').classList.contains('is-cloud')).toBe(true);
    serve(READY, null);
    await openBringHome();
    q('input[value="direct"]').checked = true;
    q('input[value="direct"]').dispatchEvent(new Event('change'));
    q('#phi-next').click();
    await vi.waitFor(() => expect(q('#phi-start')).toBeTruthy());
    expect(q('#phi-start').disabled).toBe(true); // nowhere known to put them: choose a folder first
    expect(q('#phi-start').title).toBe('Choose a folder first.');
  });
});
