/** filesui-c: the share sheet follows the household's link rules and stops the link it made. */
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { api } = await import('../api.js');
const { openShareLinkModal, applyLinkRules, LINK_RULES, readLinkRules } =
  await import('../components/fm-share-dialog.js');

const q = (s) => document.querySelector(s);
const flush = () => new Promise((r) => setTimeout(r, 0));

function settings(links = {}, extra = {}) {
  return vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === '/api/fs/settings') return { links: { ...LINK_RULES, ...links }, links_away: false, ...extra };
    if (url === '/api/fs/share-links') return [];
    throw new Error('not here');
  });
}

describe('the share sheet (filesui-c)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
    delete globalThis.kibotoUser;
  });

  it('a new link works 7 days, and the household may take "No end" away', async () => {
    settings({ allow_no_end: false });
    openShareLinkModal('/mnt/user/a.pdf', 'a.pdf', null, { isDir: false });
    expect(q('#fm-share-expires').value).toBe('168');
    await vi.waitFor(() => expect(q('#fm-share-expires option[value="0"]').hidden).toBe(true));
    expect(q('#fm-share-upload-row').hidden).toBe(true); // only a folder takes files in
    expect(q('#fm-share-people')).not.toBeNull();
  });

  it('the household default and a password on every link', async () => {
    settings({ default_days: 30, always_password: true });
    const post = vi.spyOn(api, 'post').mockResolvedValue({ token: 'tk', url: '/api/fs/shared/tk', expires_at: 1 });
    openShareLinkModal('/mnt/user/a.pdf', 'a.pdf', null, { isDir: false });
    await vi.waitFor(() => expect(q('#fm-share-expires').value).toBe('720'));
    expect(q('#fm-share-pw-on').checked).toBe(true);
    expect(q('#fm-share-pw-on').disabled).toBe(true);
    q('#fm-share-submit').click();
    expect(post).not.toHaveBeenCalled(); // no password typed yet
    q('#fm-share-password').value = 'pw-1';
    q('#fm-share-label').value = 'For Jo';
    q('#fm-share-submit').click();
    await vi.waitFor(() => expect(q('#fm-share-result-section').hidden).toBe(false));
    expect(post).toHaveBeenCalledWith(
      '/api/fs/share-links',
      expect.objectContaining({ expires_hours: 720, password: 'pw-1', label: 'For Jo' })
    );
  });

  it('"Stop the link" stops the one just made', async () => {
    settings();
    vi.spyOn(api, 'post').mockResolvedValue({ token: 'tk9', url: '/api/fs/shared/tk9', expires_at: 1 });
    const del = vi.spyOn(api, 'delete').mockResolvedValue({});
    openShareLinkModal('/mnt/user/a.pdf', 'a.pdf', null, { isDir: false });
    q('#fm-share-submit').click();
    await vi.waitFor(() => expect(q('#fm-share-result-section').hidden).toBe(false));
    expect(q('#fm-share-stop').classList.contains('is-danger')).toBe(true);
    q('#fm-share-stop').click();
    await vi.waitFor(() => expect(del).toHaveBeenCalledWith('/api/fs/share-links/tk9'));
    await vi.waitFor(() => expect(q('#modal-fm-share-link').classList.contains('open')).toBe(false));
  });

  it('offers only upload sizes up to the household rule (A11-QA-2)', async () => {
    settings({ upload_mb: 5120 });
    openShareLinkModal('/mnt/user/Inbox', 'Inbox', null, { isDir: true });
    const size = q('#fm-share-upload-mb');
    await vi.waitFor(() => expect(size.querySelector('option[value="102400"]').hidden).toBe(true));
    expect(size.querySelector('option[value="20480"]').disabled).toBe(true);
    expect(size.querySelector('option[value="1024"]').disabled).toBe(false);
    expect(size.value).toBe('5120');
    // a size chosen before the rules arrived, over the rule, comes back down to it
    size.value = '102400';
    size.dataset.touched = '1';
    applyLinkRules(q('#modal-fm-share-link'), { ...LINK_RULES, upload_mb: 1024 });
    expect(size.value).toBe('1024');
  });

  it('kids and guests see who at home can open it, and no link', async () => {
    globalThis.kibotoUser = { role_id: 'kid' };
    const get = settings();
    openShareLinkModal('/mnt/user/a.pdf', 'a.pdf', null, { isDir: false });
    await flush();
    expect(q('#fm-share-link-part')).toBeNull();
    expect(q('#fm-share-people')).not.toBeNull();
    expect(get).not.toHaveBeenCalledWith('/api/fs/share-links');
  });

  it('says whether links work away from home, with the way there for administrators', () => {
    globalThis.kibotoUser = { role_id: 'admin', scopes: ['*'] };
    openShareLinkModal('/mnt/user/a.pdf', 'a.pdf', null, { isDir: false });
    applyLinkRules(q('#modal-fm-share-link'), { ...LINK_RULES, away: false });
    expect(q('#fm-share-away-state').textContent).toBe('Not from away from home');
    applyLinkRules(q('#modal-fm-share-link'), { ...LINK_RULES, away: true });
    expect(q('#fm-share-away-state').textContent).toBe('Works away from home');
    expect(q('#fm-share-away-open').hidden).toBe(true);
  });

  it('the rules fall back to the server defaults when Files Settings cannot be read', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new Error('offline'));
    expect(await readLinkRules()).toEqual(LINK_RULES);
  });
});
