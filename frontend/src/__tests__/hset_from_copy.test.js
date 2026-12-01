import { describe, it, expect, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
const { hostSetStatus } = await import('../components/host-set-card.js');

describe('the Updates card says why the fixes wait when started from a copy', () => {
  it('names the copy and the restart', () => {
    expect(hostSetStatus({ security: { from_copy: true } })).toContain('copy of the system');
  });
  it('says nothing of it on the current system', () => {
    expect(hostSetStatus({ security: { from_copy: false } })).not.toContain('copy of the system');
  });
});
