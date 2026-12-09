/** filesui-c: the links page says Valid, Expired or Broken for each link, and filters by it. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), delete: vi.fn(), post: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn() }));

const { api } = await import('../api.js');
const { renderSharedLinks, linkKind } = await import('../components/shared-links.js');

const LINKS = [
  { token: 'v1', filename: 'a.pdf', url: '/s/v1', expires_at: 1900000000, is_active: true, state: 'valid' },
  { token: 'e1', filename: 'b.pdf', url: '/s/e1', expires_at: 1, is_expired: true, is_active: false, state: 'expired' },
  {
    token: 'b1',
    filename: 'c.pdf',
    url: '/s/b1',
    expires_at: null,
    is_active: true,
    state: 'broken',
    target_gone: true,
  },
];

describe('the links page (filesui-c)', () => {
  let mount;
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="mount"></div>';
    mount = document.getElementById('mount');
  });

  it('each link says Valid, Expired or Broken, and why a broken one is', async () => {
    api.get.mockResolvedValue(LINKS);
    await renderSharedLinks(mount, { me: 'sam' });
    const states = [...mount.querySelectorAll('.shared-link-state')].map((s) => s.textContent);
    expect(states).toEqual(['Valid', 'Expired', 'Broken']);
    expect(mount.querySelector('[data-token="b1"]').textContent).toContain('What it shares is no longer there');
    expect(mount.querySelectorAll('[data-link-stop]')).toHaveLength(3); // every link can be stopped
  });

  it('the filter shows only the links of one kind, with the counts', async () => {
    api.get.mockResolvedValue(LINKS);
    await renderSharedLinks(mount, { me: 'sam' });
    const broken = mount.querySelector('[data-link-filter="broken"]');
    expect(broken.textContent).toBe('Broken 1');
    broken.click();
    await vi.waitFor(() => expect(mount.querySelectorAll('.shared-link')).toHaveLength(1));
    expect(mount.querySelector('.shared-link').dataset.token).toBe('b1');
    expect(mount.querySelector('[data-link-filter="broken"]').getAttribute('aria-pressed')).toBe('true');
  });

  it("reads an older server's answer the same way", () => {
    expect(linkKind({ is_expired: true })).toBe('expired');
    expect(linkKind({ limit_reached: true, is_active: false })).toBe('expired');
    expect(linkKind({ is_active: false })).toBe('broken');
    expect(linkKind({ is_active: true })).toBe('valid');
  });
});
