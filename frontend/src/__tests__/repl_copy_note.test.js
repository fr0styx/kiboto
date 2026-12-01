import { describe, it, expect, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
const { copyNote } = await import('../components/management/network.js');

describe('a replication job says whether its copy kept the encryption (E2)', () => {
  it('an encrypted copy says it stays encrypted', () => {
    expect(copyNote({ last_status: 'success', copy_encryption: 'encrypted' })).toContain('stays encrypted');
  });
  it('a plain copy of an encrypted pool says so', () => {
    expect(copyNote({ last_status: 'success', copy_encryption: 'plain_of_encrypted' })).toContain('its copy is not');
  });
  it('says nothing for a plain pool, an older record or a failed run', () => {
    expect(copyNote({ last_status: 'success', copy_encryption: 'plain' })).toBe('');
    expect(copyNote({ last_status: 'success' })).toBe('');
    expect(copyNote({ last_status: 'error', copy_encryption: 'encrypted' })).toBe('');
  });
});
