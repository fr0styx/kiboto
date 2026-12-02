import { describe, it, expect, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
const { bodyHtml, keyHtml } = await import('../components/drive-replace.js');

const PLAN = {
  can: true,
  luks: true,
  needs_key: true,
  members: [
    { id: '1', label: '/dev/mapper/kb-vault-0', state: 'ONLINE' },
    { id: '2', label: 'missing drive 2', state: 'MISSING' },
  ],
  drives: [{ path: '/dev/vdg', dev: 'vdg', size_bytes: 8 * 1024 ** 3 }],
  progress: { running: false },
};

describe('an encrypted mirror asks for its key (B3-10)', () => {
  it('says the new drive is encrypted, and asks for the key when the machine keeps none', () => {
    expect(String(keyHtml({ luks: false }))).toBe('');
    expect(String(keyHtml({ luks: true, needs_key: false }))).toContain('encrypted');
    expect(String(keyHtml({ luks: true, needs_key: false }))).not.toContain('dr-key');
    const html = String(bodyHtml(PLAN));
    expect(html).toContain('id="dr-key"');
    expect(html).toContain('type="password"');
  });
});
